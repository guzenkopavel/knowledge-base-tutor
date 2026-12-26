"""Lesson state machine, independent of channel. Caller holds a short transaction."""

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import require
from ..storage import digest, uid
from . import profiles, publication, work
from .catalog.profiles import Ref
from .methods import find_methods, transition
from .work import check, one


def policy(db, actor, step):
    ref = Ref(**step["method"])
    method = next((m for m in find_methods() if m.ref == ref), None)
    if (
        not method
        or db.execute(
            """SELECT 1 FROM learning_method_blocks WHERE app_id=%s AND tenant_id=%s
        AND method=%s AND revision=%s FOR SHARE""",
            (*actor.scope, ref.id, ref.revision),
        ).fetchone()
    ):
        raise Failure(409, "paused")
    return method


def seen(db, actor):
    return {
        row[0]
        for row in db.execute(
            """SELECT DISTINCT p.family FROM learning_presentations p
        JOIN learning_attempts a ON a.id=p.attempt JOIN learning_enrollments e ON e.id=a.enrollment
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND e.activated""",
            actor.owner,
        )
    }


def enter(db, actor, enrollment, edition, step_id, reason, *, remaining=None):
    m = edition["manifest"]
    step = m["steps"][step_id]
    plan = edition["compiled"][step_id]
    method = policy(db, actor, step)
    if method.independent and plan["family"] in seen(db, actor):
        raise Failure(409, "incomplete_mapping")
    prompt = next(
        (pid for pid in plan["placements"] if m["placements"][pid]["format"] == "quiz"),
        None,
    )
    if not prompt:
        raise Failure(409, "capability_missing")
    criteria = {k: m["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
    aid = work.begin(
        db,
        enrollment,
        step=step_id,
        variant=step["variant"]["id"],
        revision=step["variant"]["revision"],
        family=plan["family"],
        mode=step["mode"],
        subject=step["type"],
        evaluation_ref=prompt,
        criteria=criteria,
        context={
            "method": step["method"],
            "recommended": plan["placements"],
            "reason": reason,
            "view": step["view"],
        },
    )
    enrollment["stage"] = (
        "observe"
        if method.phase == "explore" and method.action == "observe"
        else "answer"
    )
    enrollment["state"] = {
        "attempt": aid,
        "step": step_id,
        "reason": reason,
        "prompt": prompt,
        "remaining": step["maxRepeats"] if remaining is None else remaining,
        "meeting": enrollment["state"].get("meeting") or uid(),
    }


def enrollment(db, actor, edition_id, teacher, capabilities, *, allow_intent=False):
    from . import mastery, previews, release

    release.require("enroll")
    require(actor, "learn")
    previews.check(db, actor, edition_id, allow_intent=allow_intent)
    ed = publication.edition(db, actor, edition_id)
    from . import pilot_access

    if not pilot_access.allowed(actor, ed["manifest"]["course"]):
        raise Failure(404, "not_found")
    if mastery.selected(edition_id, db, actor):
        import os

        if not os.getenv("COURSES_MASTERY_HOME") or "mastery.v1" not in capabilities:
            raise Failure(409, "capability_missing")
    if not set(ed["manifest"]["requiredCapabilities"]) <= set(capabilities):
        raise Failure(409, "capability_missing")
    profiles.teacher_revision(db, actor, teacher)
    eid = uid()
    db.execute(
        """INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,teacher,edition_id,stage,state)
        VALUES(%s,%s,%s,%s,%s,%s,'start','{}')""",
        (eid, *actor.owner, teacher, edition_id),
    )
    row = work.owner(db, actor, eid)
    if mastery.selected(edition_id, db, actor):
        mastery.bind(db, actor, row, ed["manifest"])
        return row
    enter(db, actor, row, ed, ed["manifest"]["entry"], "Начнём с короткой пробы.")
    work.event(db, row, "enrolled", row["state"])
    return row


def context(db, actor, eid):
    e = work.owner(db, actor, eid, write=False)
    if e["executor"] == "deeptutor":
        raise Failure(409, "capability_missing")
    ed = publication.edition(db, actor, e["edition_id"])
    state = e["state"]
    a = one(
        db,
        "SELECT * FROM learning_attempts WHERE enrollment=%s AND id=%s",
        (eid, state["attempt"]),
    )
    step = ed["manifest"]["steps"][state["step"]]
    return e, ed, a, step


def allowed(e, a, step):
    stage = e["stage"]
    if e["frozen"] or stage in {"checking", "complete"}:
        return []
    if stage == "paused":
        return ["resume", "changeTeacher"]
    actions = ["pause", "changeTeacher"]
    if stage == "observe":
        return [*actions, "start"]
    if stage == "consent":
        return [*actions, "training", "clarify"]
    if stage == "feedback":
        return [*actions, "next", "appeal", "portfolio"]
    if stage == "review":
        return [*actions, "repeat"]
    actions += ["save", "clarify", "hint"]
    if a["work_revision"] and not (
        a["work_revision"] == 1 and a["context"].get("clarifies")
    ):
        actions.append("submit")
    if a["mode"] == "training":
        actions += ["example", "explain"]
    return actions


def receipt(db, actor, key, fingerprint, handler):
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",
        (digest([actor.owner, key]),),
    )
    old = db.execute(
        "SELECT fingerprint,receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
        (*actor.owner, key),
    ).fetchone()
    if old:
        if old[0] != fingerprint:
            raise Failure(409, "key_conflict")
        return old[1]
    result = {
        "key": key,
        "operationId": uid(),
        "state": "confirmed",
        "revision": None,
        "actions": [],
        **handler(),
    }
    db.execute(
        "INSERT INTO learning_operations VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (result["operationId"], *actor.owner, key, fingerprint, Jsonb(result)),
    )
    return result


def show(db, actor, e, ed, a, pid):
    """Commit the exposure before any bytes reach a channel. Replays are harmless."""
    state = e["state"]
    m = ed["manifest"]
    step = m["steps"][state["step"]]
    policy(db, actor, step)
    if pid not in ed["compiled"][state["step"]]["placements"]:
        raise Failure()
    p = m["placements"][pid]
    if e["stage"] in {"paused", "consent", "checking", "complete"} or e["frozen"]:
        raise Failure(409, "paused")
    if a["mode"] != "training" and (p["assists"] or p["role"] != "assess"):
        raise Failure(403, "action_denied")
    from .tool_sources import family_semantic

    semantic = family_semantic(a["family"])
    if semantic:
        owner = digest(list(actor.owner))
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,43))",
            (digest([owner, semantic]),),
        )
        already = db.execute(
            "SELECT 1 FROM learning_presentations WHERE attempt=%s AND placement=%s",
            (a["id"], pid),
        ).fetchone()
        origin = a["context"].get("exposure")
        if not already and origin:
            already = db.execute(
                """SELECT 1 FROM learning_attempts original
                JOIN learning_presentations shown ON shown.attempt=original.id
                WHERE original.id=%s AND original.enrollment=%s AND original.closed
                AND original.family=%s AND original.variant=%s AND original.variant_revision=%s
                AND original.mode=%s
                AND original.evaluation_ref=%s AND shown.placement=%s""",
                (origin, e["id"], a["family"], a["variant"], a["variant_revision"],
                 a["mode"], a["evaluation_ref"], pid),
            ).fetchone()
        if (
            a["mode"] != "training"
            and not already
            and (
                a["family"] in seen(db, actor)
                or db.execute(
                    """SELECT 1 FROM learning_tool_instances i JOIN learning_tool_deliveries d
                ON d.instance=i.id WHERE i.owner=%s AND i.semantic=%s LIMIT 1""",
                    (owner, semantic),
                ).fetchone()
            )
        ):
            raise Failure(409, "fresh_task_required")
    shown = db.execute(
        """INSERT INTO learning_presentations(attempt,placement,teacher,method,resource,family,assistance)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            a["id"],
            pid,
            e["teacher"],
            Jsonb(step["method"]),
            Jsonb(p["resource"]),
            a["family"],
            p["assists"],
        ),
    )
    if shown.rowcount:
        work.assist(db, a, p["assists"], pid)
        work.event(
            db,
            e,
            "shown",
            {
                "placement": pid,
                "attempt": a["id"],
                "method": step["method"],
                "teacher": e["teacher"],
            },
        )


def advance(db, e, command, result):
    """Called inside assessment.finish; the next step still requires user intent."""
    passed = all(o.level == "complete" for o in result.observations)
    e["state"].update(
        outcome="success" if passed else "difficulty",
        submission=command.submissionId,
        reason="Все части выполнены." if passed else "Пора разобрать затруднение.",
    )
    return ["next", "appeal", "portfolio"]


def move(db, actor, e, ed, a, target, reason, remaining=None):
    if target == "@pause":
        e["state"].update(
            previous=e["stage"], reason="Нужна новая проба или дополнительный разбор."
        )
        e["stage"] = "paused"
    elif target == "@finish":
        e["stage"] = "complete"
        e["state"]["reason"] = (
            "Маршрут завершён. Сверьте подтверждённые действия в профиле."
        )
        profiles.end_session(db, actor, e["state"]["meeting"])
    else:
        db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (a["id"],))
        enter(db, actor, e, ed, target, reason, remaining=remaining)


def clarify_submission(db, e, a):
    """A new physical attempt keeps the original exposure and all shown assistance."""
    old = a["id"]
    db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (old,))
    context = a["context"]
    context.setdefault("exposure", old)
    context["clarifies"] = old
    aid = work.begin(
        db,
        e,
        step=a["step"],
        variant=a["variant"],
        revision=a["variant_revision"],
        family=a["family"],
        mode=a["mode"],
        subject=a["subject_type"],
        evaluation_ref=a["evaluation_ref"],
        criteria=a["criteria"],
        context=context,
    )
    db.execute(
        "UPDATE learning_attempts SET assistance=%s,work_revision=1 WHERE id=%s",
        (Jsonb(a["assistance"]), aid),
    )
    db.execute(
        """INSERT INTO learning_work(attempt,revision,parts,attachments,input,confirmed,edits)
        SELECT %s,1,parts,attachments,input,false,edits FROM learning_work WHERE attempt=%s AND revision=%s""",
        (aid, old, a["work_revision"]),
    )
    e["state"]["attempt"] = aid
    e["stage"] = "answer"


def act(db, actor, eid, version, data):
    e = work.owner(db, actor, eid)
    if e["executor"] == "deeptutor":
        raise Failure(409, "capability_missing")
    check(e["version"] == version and e["generation"] == data["generation"])
    a = work.active(db, e, data["attemptId"])
    ed = publication.edition(db, actor, e["edition_id"])
    m = ed["manifest"]
    state = e["state"]
    k = state["step"]
    step = m["steps"][k]
    action = data["action"]
    check(action in allowed(e, a, step))
    if action not in {"pause", "changeTeacher"}:
        policy(db, actor, step)
    if action == "pause":
        state.update(previous=e["stage"])
        e["stage"] = "paused"
        profiles.end_session(db, actor, state["meeting"])
    elif action == "resume":
        e["stage"] = state.pop("previous")
        state["meeting"] = uid()
    elif action == "changeTeacher":
        profiles.teacher_revision(db, actor, data["selection"])
        e["teacher"] = data["selection"]
    elif action == "start":
        e["stage"] = "answer"
    elif action == "next":
        target, left = transition(m, k, state["outcome"], state["remaining"])
        move(
            db, actor, e, ed, a, target, state["reason"], left if target == k else None
        )
    elif action == "hint" and a["mode"] != "training":
        e["stage"] = "consent"
    elif action == "clarify" and e["stage"] == "consent":
        e["stage"] = "answer"
    elif action == "repeat":
        clarify_submission(db, e, a)
        state["reason"] = (
            "Уточните формулировку и сохраните новую версию. Условия помощи сохранены."
        )
    elif action == "training":
        target = step["transitions"]["difficulty"]
        if target in m["steps"] and m["steps"][target]["mode"] == "training":
            move(
                db,
                actor,
                e,
                ed,
                a,
                target,
                "Вы выбрали тренировку. Исходная работа сохранена.",
            )
        else:
            move(db, actor, e, ed, a, "@pause", "")
    elif action in {"hint", "example", "explain"}:
        pid = data.get("selection")
        if not pid or pid == state["prompt"]:
            raise Failure(422, "invalid_input")
        show(db, actor, e, ed, a, pid)
    elif action == "clarify":
        preferences = {
            "compact": {"length": "compact", "questions": "none"},
            "example": {"start": "example"},
            "watch": {"start": "watch", "questions": "none"},
        }
        if data.get("selection") in preferences:
            profiles.request(
                db,
                actor,
                e["teacher"],
                course=m["course"],
                session=state["meeting"],
                values=preferences[data["selection"]],
            )
    else:
        raise Failure(422, "invalid_input")
    work.event(
        db,
        e,
        action,
        {
            "teacher": e["teacher"],
            "step": k,
            "attempt": a["id"],
            "reason": e["state"]["reason"],
        },
    )
    return {"resourceId": eid, "version": e["version"]}
