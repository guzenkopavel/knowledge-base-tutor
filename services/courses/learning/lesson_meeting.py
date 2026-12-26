"""Local meeting lifecycle. Closing never requires a live teacher process."""
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..storage import digest, uid
from . import mastery, profiles, work


def _view(e):
    return {"id": e["state"]["meeting"], "status": "closed" if e["state"].get("meetingClosed") else "open",
            "revision": e["version"], "generation": e["generation"]}


def view(db, actor, eid):
    e, _ = mastery.binding(db, actor, eid)
    return _view(e)


def _spaces_stop(db, binding):
    # Keep the last confirmed position, never extrapolate an unobserved frame.
    with db.cursor(row_factory=dict_row) as cur:
        spaces = cur.execute("SELECT id,revision,state FROM learning_lesson_spaces WHERE binding=%s FOR UPDATE",
                             (binding,)).fetchall()
    for s in spaces:
        state = dict(s["state"])
        with db.cursor(row_factory=dict_row) as cur:
            last = cur.execute("""SELECT receipt FROM learning_lesson_space_observations
                WHERE space=%s AND revision=%s ORDER BY created DESC LIMIT 1""",
                (s["id"], s["revision"])).fetchone()
        if last and last["receipt"].get("position") is not None:
            state["position"] = last["receipt"]["position"]
        state.update(playing=False, startedAt=None)
        db.execute("UPDATE learning_lesson_spaces SET revision=revision+1,state=%s WHERE id=%s",
                   (Jsonb(state), s["id"]))


def _change(db, actor, eid, version, key, data, closing):
    operation = "lessonMeetingClose" if closing else "lessonMeetingResume"
    fingerprint = digest([operation, {"id": eid}, data, version])
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",
               (digest([actor.owner, key]),))
    old = db.execute("""SELECT fingerprint,receipt FROM learning_operations
        WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s""",
        (*actor.owner, key)).fetchone()
    if old:
        if old[0] not in {fingerprint, legacy_fingerprint(operation, eid, version, data)}:
            raise Failure(409, "key_conflict")
        return old[1]
    e, b = mastery.binding(db, actor, eid, lock=True)
    work.check(isinstance(data, dict) and set(data) == {"generation", "meetingId"}
               and type(data["generation"]) is int and data["generation"] == e["generation"]
               and data["meetingId"] == e["state"].get("meeting")
               and type(version) is int and version == e["version"])
    closed = bool(e["state"].get("meetingClosed"))
    from . import lesson_presentations

    if closing and not closed:
        from . import meeting_review

        pending = [r[0] for r in db.execute(
            """SELECT id FROM learning_mastery_commands WHERE binding=%s
            AND payload->>'purpose'='answer' AND payload->>'meetingId'=%s
            AND status IN ('queued','sent','unknown','review')""",
            (b["id"], e["state"]["meeting"]),
        )]
        meeting_review.capture(db, e, e["state"]["meeting"], pending)
        e["state"].update(meetingClosed=True, meetingPreviousStage=e["stage"])
        e["stage"] = "paused"
        profiles.end_session(db, actor, e["state"]["meeting"])
        db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s", (b["id"],))
        lesson_presentations.meeting_boundary(db, b["id"], b["action_version"])
        db.execute("""UPDATE learning_mastery_voice_grants SET closed=true,active_turn=NULL
                      WHERE target_kind='mastery' AND target_id=%s AND NOT closed""", (eid,))
        _spaces_stop(db, b["id"])
        work.event(db, e, "meeting-closed", {"meeting": e["state"]["meeting"]})
    elif not closing and closed:
        e["stage"] = e["state"].pop("meetingPreviousStage", "mastery")
        e["state"].pop("meetingClosed", None)
        e["state"]["meeting"] = uid()
        db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s", (b["id"],))
        lesson_presentations.meeting_boundary(db, b["id"], b["action_version"])
        if e["state"].pop("pendingMasteryStart", False):
            work.check(b["status"] == "ready")
            command = uid()
            root = mastery._root_turn(db, b["id"], command, "message")
            payload = {"purpose": "message", "text": "Продолжи занятие."}
            scope = teacher_scope(db, actor, e)
            if scope:
                payload["teacherScope"] = scope
            db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn)
                VALUES(%s,%s,'turn',%s,%s)""",
                (command, b["id"], Jsonb(payload), root))
            db.execute("UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],))
        else:
            ensure_attempt(db, actor, e, b)
        work.event(db, e, "meeting-resumed", {"meeting": e["state"]["meeting"]})
    ident = uid()
    return mastery._store_receipt(db, actor, key, fingerprint, ident, e["version"], "confirmed", eid)


def legacy_fingerprint(operation, eid, version, data):
    return digest([operation, eid, version, data])


def close(db, actor, eid, version, key, data):
    return _change(db, actor, eid, version, key, data, True)


def resume(db, actor, eid, version, key, data):
    return _change(db, actor, eid, version, key, data, False)


def teacher_scope(db, actor, e):
    if not e["state"].get("teacherContext"):
        return None
    return {"id": e["teacher"], "revision": profiles.teacher_revision(db, actor, e["teacher"]),
            "meeting": e["state"]["meeting"]}


def change_teacher(db, actor, eid, version, data):
    """Change the teacher only at a closed, reconciled meeting boundary."""
    e, b = mastery.binding(db, actor, eid, lock=True)
    work.check(type(version) is int and version == e["version"]
               and data["generation"] == e["generation"]
               and data["meetingId"] == e["state"].get("meeting")
               and e["state"].get("meetingClosed") and e["stage"] == "paused"
               and not e["state"].get("changeBoundary")
               and b["status"] in {"ready", "waiting_input", "rejected"})
    work.check(not mastery._unverified_answer(db, e, b))
    work.check(not db.execute("""SELECT 1 FROM learning_mastery_commands WHERE binding=%s
        AND status IN ('queued','sent','unknown') LIMIT 1""", (b["id"],)).fetchone())
    teacher = data["teacherId"]
    profiles.teacher_revision(db, actor, teacher)
    work.check(teacher != e["teacher"])
    previous = e["teacher"]
    e["teacher"] = teacher
    e["state"]["teacherContext"] = True
    db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s", (b["id"],))
    from . import lesson_presentations

    lesson_presentations.meeting_boundary(db, b["id"], b["action_version"])
    db.execute("""UPDATE learning_mastery_voice_grants SET closed=true,active_turn=NULL
        WHERE target_kind='mastery' AND target_id=%s AND NOT closed""", (eid,))
    work.event(db, e, "teacher-changed", {"previousTeacher": previous, "teacher": teacher,
                                         "meeting": e["state"]["meeting"]})
    return {"resourceId": eid, "version": e["version"]}


def ensure_attempt(db, actor, e, b):
    """Restore a pending native card after a paused reconciliation."""
    held = b["public_state"].get("heldQuestionId") or b["public_state"].get("questionId")
    if (e["stage"] == "paused" or e["state"].get("changeBoundary") or e["state"].get("attempt") or not held
            or b["status"] not in {"ready", "waiting_input"}):
        return
    from . import publication
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    from . import assistance

    criteria = assistance.criteria_for(manifest, (b["snapshot"] or {}).get("state", {}))
    e["state"]["attempt"] = work.begin(
        db, e, step="mastery", variant="mastery", revision=1, family=b["id"], mode="training",
        subject=manifest["steps"][manifest["entry"]]["type"], evaluation_ref=held, criteria=criteria,
        context={"binding": b["id"], "question": held,
                 "goal": assistance.goal_for(manifest, (b["snapshot"] or {}).get("state", {}))})
