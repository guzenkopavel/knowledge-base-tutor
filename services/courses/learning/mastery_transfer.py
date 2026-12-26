"""Fenced executor handoff. Programme, work and evidence remain in Courses."""

import logging
import os
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..engine.deeptutor.guard import GuardDenied, LessonGuard
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import mastery_guard, publication, work
from .port import MasterySnapshot

log = logging.getLogger(__name__)


def _rows(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchall()


def _operator(db, actor, eid, *, lock=True):
    require(authorize(db, *actor.owner, actor.revision), "transfer")
    return work.owner(db, actor, eid, write=lock)


def _binding(db, ident):
    return work.one(db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (ident,))


def _transfer(db, actor, eid, ident):
    _operator(db, actor, eid, lock=False)
    return work.one(db, """SELECT * FROM learning_mastery_transfers
        WHERE enrollment=%s AND id=%s AND account_revision=%s""", (eid, ident, actor.revision))


def _view(db, t):
    source, target = _binding(db, t["source_binding"]), _binding(db, t["target_binding"])
    return {"id": t["id"], "requestKey": t["request_key"], "revision": t["revision"], "source": source["provider"],
            "target": target["provider"], "generation": target["generation"],
            "status": t["state"], "checksum": t["checksum"], "report": t["report"]}


def read(db, actor, eid, ident):
    return _view(db, _transfer(db, actor, eid, ident))


def is_rollback(actor, eid, ident):
    with connect() as db:
        return bool(_transfer(db, actor, eid, ident)["rollback_of"])


def index(db, actor, eid):
    e = work.owner(db, actor, eid, write=False)
    allowed = "transfer" in authorize(db, *actor.owner, actor.revision).grants
    rows = _rows(db, """SELECT * FROM learning_mastery_transfers WHERE enrollment=%s
        AND account_revision=%s ORDER BY created DESC,id DESC""", (eid, actor.revision)) if allowed else []
    return {"canTransfer": allowed, "version": e["version"],
            "transfers": [_view(db, row) for row in rows]}


def _quiescent(db, eid, binding):
    consent = db.execute("""SELECT 1 FROM learning_mastery_training_consent c
        JOIN learning_attempts a ON a.id=c.attempt
        WHERE a.enrollment=%s AND NOT a.closed LIMIT 1""", (eid,)).fetchone()
    if consent:
        raise Failure(409, "transfer_consent_active")
    pending = db.execute("""SELECT 1 FROM learning_mastery_commands WHERE binding=%s
        AND status IN ('queued','sent','unknown','review') LIMIT 1""", (binding,)).fetchone()
    unknown_spend = db.execute("""SELECT 1 FROM learning_mastery_spend
        WHERE binding=%s AND used IS NULL LIMIT 1""", (binding,)).fetchone()
    jobs = db.execute("""SELECT 1 FROM outbox_v2 WHERE enrollment=%s
        AND status IN ('queued','sent','unknown','review') LIMIT 1""", (eid,)).fetchone()
    reviews = db.execute("""SELECT 1 FROM learning_review_jobs j
        JOIN learning_review_boundaries b ON b.meeting=j.meeting
        WHERE b.enrollment=%s AND j.status='processing' LIMIT 1""", (eid,)).fetchone()
    changes = db.execute("""SELECT 1 FROM learning_outcome_changes WHERE enrollment=%s
        AND (status IN ('preparing','pending','unknown')
          OR (status='accepted' AND candidate_enrollment IS NOT NULL)
          OR revision_phase IN ('prepare_native','preview_sent','commit_sent')
          OR (lease IS NOT NULL AND expires>clock_timestamp())) LIMIT 1""", (eid,)).fetchone()
    work.check(not pending and not unknown_spend and not jobs and not reviews and not changes)


def _course(db, e):
    """Only this enrollment's necessary records, with current work kept verbatim."""
    eid = e["id"]
    attempts = _rows(db, """SELECT a.id,a.step,a.variant,a.variant_revision,a.family,
        a.mode,a.subject_type,a.evaluation_ref,a.criteria,a.assistance,a.context,
        a.work_revision,a.closed,
        CASE WHEN NOT a.closed THEN to_jsonb(w) - 'created' ELSE NULL END AS work,
        s.id AS submission,s.work_revision AS submitted_revision,s.conditions
        FROM learning_attempts a LEFT JOIN learning_work w
          ON w.attempt=a.id AND w.revision=a.work_revision
        LEFT JOIN learning_submissions s ON s.attempt=a.id
        WHERE a.enrollment=%s ORDER BY a.created,a.id""", (eid,))
    deliveries = _rows(db, """SELECT p.attempt,p.placement,p.method,p.resource,p.family,p.assistance
        FROM learning_presentations p JOIN learning_attempts a ON a.id=p.attempt
        WHERE a.enrollment=%s ORDER BY p.attempt,p.placement""", (eid,))
    decisions = _rows(db, """SELECT o.id,o.submission,o.criterion,o.revision AS criterion_revision,
        d.revision,d.decision,d.status,d.reason FROM learning_observations o
        JOIN learning_submissions s ON s.id=o.submission JOIN learning_attempts a ON a.id=s.attempt
        JOIN decision_revisions d ON d.observation=o.id WHERE a.enrollment=%s
        ORDER BY o.id,d.revision""", (eid,))
    evidence = _rows(db, """SELECT r.submission,r.criterion,r.evidence_digest,r.evidence
        FROM learning_review_evidence r JOIN learning_submissions s ON s.id=r.submission
        JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s
        ORDER BY r.submission,r.criterion,r.evidence_digest""", (eid,))
    provenance = _rows(db, """SELECT p.attempt,p.revision,p.provenance
        FROM learning_presentation_work p JOIN learning_attempts a ON a.id=p.attempt
        WHERE a.enrollment=%s ORDER BY p.attempt,p.revision""", (eid,))
    presentations = _rows(db, """SELECT p.id,p.binding,p.command,p.goal,p.criterion,p.instance,
        p.context,p.address,p.parts,p.revision,p.control,p.question_id,p.action_id,p.action_version
        FROM learning_lesson_presentations p JOIN learning_mastery_bindings b ON b.id=p.binding
        WHERE b.enrollment=%s ORDER BY p.id""", (eid,))
    observations = _rows(db, """SELECT o.presentation,o.sequence,o.receipt
        FROM learning_lesson_presentation_observations o
        JOIN learning_lesson_presentations p ON p.id=o.presentation
        JOIN learning_mastery_bindings b ON b.id=p.binding WHERE b.enrollment=%s
        ORDER BY o.presentation,o.sequence""", (eid,))
    consents = _rows(db, """SELECT c.binding,c.action_version,c.action_id,c.attempt,
        c.account_revision,c.decision FROM learning_mastery_training_consent c
        JOIN learning_mastery_bindings b ON b.id=c.binding WHERE b.enrollment=%s
        ORDER BY c.binding,c.action_version,c.action_id""", (eid,))
    presentation_consents = _rows(db, """SELECT c.* FROM learning_lesson_presentation_consents c
        JOIN learning_mastery_bindings b ON b.id=c.binding WHERE b.enrollment=%s
        ORDER BY c.id""", (eid,))
    delivery = _rows(db, """SELECT d.binding,d.delivery_id,d.sequence,d.action_id,d.channel,
        d.kind,d.fragment_id,d.from_offset,d.to_offset FROM learning_mastery_delivery d
        JOIN learning_mastery_bindings b ON b.id=d.binding WHERE b.enrollment=%s
        ORDER BY d.binding,d.delivery_id,d.sequence""", (eid,))
    voice = _rows(db, """SELECT g.call_id,g.scope,g.scope_rev,o.request_id,o.delivery_id,
        o.content_rev,o.last_seq,o.span_start,o.span_end,o.terminal,o.termination
        FROM learning_mastery_voice_grants g JOIN learning_mastery_voice_outputs o USING(call_id)
        WHERE g.target_kind='mastery' AND g.target_id=%s ORDER BY g.call_id,o.request_id""", (eid,))
    budgets = _rows(db, """SELECT s.binding,s.request,s.reserved,s.used,s.root_turn
        FROM learning_mastery_spend s JOIN learning_mastery_bindings b ON b.id=s.binding
        WHERE b.enrollment=%s ORDER BY s.binding,s.request""", (eid,))
    proposals = _rows(db, """SELECT id,generation,base_edition,version,digest,request,
        comparison,candidate,status,candidate_enrollment FROM learning_outcome_changes
        WHERE enrollment=%s ORDER BY id""", (eid,))
    review_jobs = _rows(db, """SELECT j.id,j.submission,j.input_digest,j.status
        FROM learning_review_jobs j JOIN learning_submissions s ON s.id=j.submission
        JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s ORDER BY j.id""", (eid,))
    last = db.execute("SELECT coalesce(max(seq),0) FROM learning_events WHERE enrollment=%s",
                      (eid,)).fetchone()[0]
    state = {k: v for k, v in e["state"].items() if k != "mastery"}
    return last, {"stage": e["stage"], "state": state, "attempts": attempts,
                  "deliveries": deliveries, "decisions": decisions, "evidence": evidence,
                  "provenance": provenance, "presentations": presentations,
                  "observations": observations, "consents": consents,
                  "presentationConsents": presentation_consents, "delivery": delivery,
                  "voice": voice, "budgets": budgets, "proposals": proposals, "reviews": review_jobs}


def _action(b):
    # This is the server's allowlisted public projection, including the visible
    # transcript and delivery references. Native traces never enter it.
    return dict(b["public_state"])


def inherited(db, binding, presentation, version):
    """A transferred display is usable only on the exact switched action."""
    report = _inherited_report(db, binding, version)
    return bool(report and presentation in report.get("inheritedPresentations", []))


def _inherited_report(db, binding, version):
    result = db.execute("""SELECT t.report,s.public_state,b.public_state
        FROM learning_mastery_transfers t JOIN learning_mastery_bindings s ON s.id=t.source_binding
        JOIN learning_mastery_bindings b ON b.id=t.target_binding
        WHERE t.target_binding=%s AND t.state='switched'""", (binding,)).fetchone()
    if not result:
        return None
    report, source, current = result
    action = report.get("inheritedActionId", source.get("actionId"))
    if (report.get("inheritedActionVersion", report.get("switchActionVersion")) != version
            or not action or current.get("actionId") != action):
        return None
    return report


def meeting_boundary(db, binding, version):
    """Carry only the same inherited action over an explicit meeting boundary."""
    report = _inherited_report(db, binding, version)
    if report:
        report = {**report, "inheritedActionVersion": version + 1}
        db.execute("""UPDATE learning_mastery_transfers SET report=%s
            WHERE target_binding=%s AND state='switched'""", (Jsonb(report), binding))
        # The original presentation remains the single cursor. Fence clients
        # holding its previous revision, and stop control at the boundary.
        db.execute("""UPDATE learning_lesson_presentations SET revision=revision+1,
            control=control || %s WHERE id=ANY(%s)""",
            (Jsonb({"playing": False, "startedAt": None, "controller": "teacher",
                    "offerControl": False}), report.get("inheritedPresentations", [])))


def read_boundary(db, binding, public, state, version):
    """Restore an inherited display only after a proven unchanged read."""
    old = (binding.get("snapshot") or {}).get("state") or {}
    current = binding["public_state"]
    if (not current.get("questionId") or not current.get("actionId")
        or any(public.get(k) != current.get(k) for k in ("actionId", "questionId"))
        or any(state.get(k) != old.get(k) for k in ("pending_question", "active_action", "active_point_id"))):
        return
    row = db.execute("""SELECT t.id,t.report,t.snapshot,t.checksum,s.public_state
        FROM learning_mastery_transfers t JOIN learning_mastery_bindings s ON s.id=t.source_binding
        WHERE t.target_binding=%s AND t.state='switched'""", (binding["id"],)).fetchone()
    if not row:
        return
    tid, report, snapshot, checksum, source = row
    if (not report.get("verified") or not snapshot or digest(snapshot) != checksum
        or any(source.get(k) != current.get(k) for k in ("actionId", "questionId"))
        or report.get("inheritedActionId") != current["actionId"]
        or (snapshot.get("providerState") or {}).get("pending_question") != state.get("pending_question")
        or report.get("inheritedActionVersion", report.get("switchActionVersion")) == version):
        return
    # Only reads and proven pre-start refusals can preserve this action.
    unsafe = db.execute("""SELECT 1 FROM learning_mastery_commands c
        LEFT JOIN learning_mastery_events o ON o.binding=c.binding
          AND o.event_id='course-outcome:' || c.id AND o.type='command_outcome'
        WHERE c.binding=%s AND c.kind<>'read' AND
          (c.status<>'rejected' OR coalesce(o.data->>'reason','') NOT IN
            ('not_started','native_failed_unchanged')) LIMIT 1""", (binding["id"],)).fetchone()
    if unsafe:
        return
    ids = report.get("inheritedPresentations", [])
    for ident in ids:
        p = db.execute("""SELECT action_id,question_id FROM learning_lesson_presentations
            WHERE id=%s""", (ident,)).fetchone()
        if not p or p[0] != current["actionId"] or p[1] != (state.get("pending_question") or {}).get("question_id"):
            return
    report = {**report, "inheritedActionVersion": version}
    db.execute("UPDATE learning_mastery_transfers SET report=%s WHERE id=%s",
               (Jsonb(report), tid))
    db.execute("""UPDATE learning_lesson_presentations SET revision=revision+1,
        control=control || %s WHERE id=ANY(%s)""",
        (Jsonb({"playing": False, "startedAt": None, "controller": "teacher",
                "offerControl": False}), ids))


def current_presentations(db, b):
    ids = [r[0] for r in db.execute("""SELECT id FROM learning_lesson_presentations
        WHERE binding=%s AND action_version=%s AND action_id=%s ORDER BY id""",
        (b["id"], b["action_version"], b["public_state"].get("actionId")))]
    previous = _inherited_report(db, b["id"], b["action_version"])
    if previous:
        ids.extend(previous.get("inheritedPresentations", []))
    return sorted(set(ids))


def retained_voice(db, actor, eid, current, attempt, scope):
    """Allow an already saved dictation only through verified switches of this work."""
    if (scope.get("purpose") != "answer" or scope.get("actionId") != current["public_state"].get("actionId")
            or scope.get("questionId") != current["public_state"].get("questionId")
            or type(scope.get("generation")) is not int or type(scope.get("version")) is not int):
        return False
    chain = attempt["context"].get("transferBindings", [])
    cursor = current
    for expected in reversed(chain):
        if cursor["generation"] == scope["generation"]:
            break
        transfer = work.one(db, """SELECT * FROM learning_mastery_transfers
            WHERE enrollment=%s AND target_binding=%s AND source_binding=%s
            AND account_revision=%s AND state='switched'""", (eid, cursor["id"], expected, actor.revision))
        snap = transfer["snapshot"] or {}
        if (not transfer["report"].get("verified") or digest(snap) != transfer["checksum"]
                or snap.get("scope", {}).get("enrollmentId") != eid
                or snap.get("course", {}).get("state", {}).get("attempt") != attempt["id"]
                or snap.get("action", {}).get("actionId") != scope.get("actionId")
                or snap.get("action", {}).get("questionId") != scope.get("questionId")):
            return False
        cursor = _binding(db, expected)
        if cursor["enrollment"] != eid or cursor["account_revision"] != actor.revision:
            return False
    return (cursor["generation"] == scope["generation"]
            and scope["version"] <= cursor["action_version"]
            and cursor["public_state"].get("actionId") == scope.get("actionId")
            and cursor["public_state"].get("questionId") == scope.get("questionId"))


def _guard_identity(actor, b, grants, tools):
    return LessonGuard(scope=actor.owner, generation=b["generation"],
        sources=mastery_guard._fragments(grants), tools=mastery_guard.STUDY_TOOLS,
        purpose="study", max_output_tokens=1024, max_input_bytes=1_000_000,
        authorize=lambda *_: False, reserve=lambda *_: False, settle=lambda *_: None,
        lesson_tools=(lambda *_: None) if tools else None).identity()


def transfer_guard(actor, transfer_id, binding, phase):
    """Read/import only. This guard cannot call a model or issue a lesson command."""
    with connect() as db:
        t = work.one(db, "SELECT * FROM learning_mastery_transfers WHERE id=%s", (transfer_id,))
        _operator(db, actor, t["enrollment"], lock=False)
        b = _binding(db, binding)
        guard = work.one(db, "SELECT * FROM learning_mastery_guards WHERE binding=%s", (binding,))
        e = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (t["enrollment"],))
        work.check(e["frozen"] and t["account_revision"] == actor.revision
                   and t["state"] in {"frozen", "prepared", "paused"}
                   and b["enrollment"] == e["id"]
                   and binding in {t["source_binding"], t["target_binding"]}
                   and phase in {"export", "import"})
        grants = guard["grants"]
        topic = b["topic"]
        exposed = {r[0] for r in db.execute(
            "SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (binding,))}
    active = [g for g, f in zip(grants, mastery_guard._fragments(grants), strict=True)
              if f.key in exposed]
    mastery_guard._check_grants(actor, active)
    # The persisted grant contains identities and hashes, never source text.
    # The native journal may retain any previously exposed fragment. Restore
    # only those fragments after checking their current Library permission.
    if active:
        with mastery_guard.gateway(actor) as library:
            for grant in active:
                text = mastery_guard._read(library, grant["placement"])
                if grant.get("derived_goal"):
                    text = topic.get("proposals", {}).get(grant["derived_goal"], "")
                if mastery_guard._hash(text) != grant["sha256"]:
                    raise GuardDenied("source_changed")
                grant["text"] = text

    def allow(ident, stage, _guard):
        if ident != binding or stage not in {"binding", "path_read", "delivery",
                                             "transfer_export", "transfer_import"}:
            return False
        if stage == "transfer_import" and binding != t["target_binding"]:
            return False
        with connect() as db:
            _operator(db, actor, t["enrollment"], lock=False)
            live = work.one(db, "SELECT * FROM learning_mastery_transfers WHERE id=%s", (transfer_id,))
            e = work.one(db, "SELECT frozen FROM learning_enrollments WHERE id=%s", (t["enrollment"],))
            valid = (e["frozen"] and live["account_revision"] == actor.revision
                     and live["state"] in {"frozen", "prepared", "paused"}
                     and live["source_binding"] == t["source_binding"]
                     and live["target_binding"] == t["target_binding"])
        if valid:
            keys = {s.key for s in _guard.active_sources}
            mastery_guard._check_grants(actor, [g for g, s in
                zip(grants, mastery_guard._fragments(grants), strict=True) if s.key in keys])
        return valid

    def denied(*_):
        raise GuardDenied("transfer_read_only")

    result = LessonGuard(scope=actor.owner, generation=b["generation"],
        sources=mastery_guard._fragments(grants), tools=mastery_guard.STUDY_TOOLS,
        purpose="study", max_output_tokens=1024, max_input_bytes=1_000_000,
        authorize=allow, reserve=denied, settle=denied,
        lesson_tools=denied if guard["lesson_tools"] else None)
    work.check(result.identity() == guard["identity"])
    return result


def _provider(actor, tid, b, phase):
    guard = transfer_guard(actor, tid, b["id"], phase)
    if b["provider"] == "deeptutor":
        from ..engine.deeptutor.mastery import MasteryAdapter

        home = os.getenv("COURSES_MASTERY_HOME")
        if not home:
            raise Failure(503, "dependency_unavailable")
        return MasteryAdapter(Path(home), guard=guard)
    from .portable_mastery import PortableProvider

    with connect() as db:
        t = work.one(db, "SELECT enrollment FROM learning_mastery_transfers WHERE id=%s", (tid,))
        e = work.one(db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (t["enrollment"],))
        manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    home = os.getenv("COURSES_MASTERY_HOME")
    if not home:
        raise Failure(503, "dependency_unavailable")
    return PortableProvider(Path(home),
                            guard=guard, manifest=manifest)


def portable_links(db, e, b, manifest):
    """Only a Courses-bound open card may be submitted by the portable runtime."""
    from . import assistance, lesson_assessment, mastery

    state = (b["snapshot"] or {}).get("state") or {}
    question = (state.get("pending_question") or {}).get("question_id")
    point = state.get("active_point_id")
    attempt = e["state"].get("attempt")
    if not question or not point or not attempt:
        return {}
    a = work.active(db, e, attempt)
    public_id = mastery._public_id(b.get("public_namespace") or b["id"], "question", question)
    goal = assistance.goal_for(manifest, state)
    placement = a["evaluation_ref"]
    if placement not in manifest["placements"]:
        return {}
    sid, step = lesson_assessment.review_step(manifest, placement)
    expected = {k: manifest["criteria"][k]["criterion"]["revision"]
                for k in step["criteria"]} if step else {}
    if (b["public_state"].get("questionId") != public_id or a["context"].get("question") != public_id
        or not goal or a["context"].get("goal") != goal
        or a["mode"] != "assessment" or not step or a["context"].get("reviewStep") != sid
        or a["step"] != sid or a["variant"] != step["variant"]["id"]
        or a["variant_revision"] != step["variant"]["revision"]
        or manifest["placements"][placement]["goal"] != goal
        or manifest["placements"][placement]["purpose"] != "assess"
        or set(a["context"].get("eligibleCriteria", [])) != set(expected)
        or a["criteria"] != expected):
        return {}
    return {question: {"native_question_id": question, "public_question_id": public_id, "point_id": point,
                        "goal_id": goal, "criteria": sorted(a["criteria"]),
                        "review_step": sid, "placement_id": placement,
                        "variant_id": a["variant"], "variant_revision": a["variant_revision"],
                        "criterion_revisions": expected}}


def _snapshot(db, actor, e, b, native):
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    seq, course = _course(db, e)
    return MasterySnapshot(schemaVersion="3", scope={"app": actor.app, "tenant": actor.tenant,
        "subject": actor.subject, "enrollmentId": e["id"]}, generation=e["generation"],
        stateVersion=e["version"], editionId=e["edition_id"], manifestDigest=digest(manifest),
        lastSeq=seq, course=course, action=_action(b), providerState=native)


def prepare(actor, eid, version, key, data):
    target, undo = data["target"], data.get("rollbackOf")
    if target not in {"deeptutor", "portable"}:
        raise Failure(422, "invalid_input")
    fingerprint = digest([version, target, undo])
    with connect() as db:
        e = _operator(db, actor, eid)
        prior = db.execute("""SELECT id,fingerprint FROM learning_mastery_transfers
            WHERE enrollment=%s AND request_key=%s""", (eid, key)).fetchone()
        if prior:
            if prior[1] != fingerprint:
                raise Failure(409, "key_conflict")
            return read(db, actor, eid, prior[0])
        work.check(e["executor"] == "deeptutor" and not e["frozen"] and e["version"] == version)
        source = work.one(db, """SELECT * FROM learning_mastery_bindings
            WHERE enrollment=%s AND generation=%s FOR UPDATE""", (eid, e["generation"]))
        work.check(source["provider"] != target and source["account_revision"] == actor.revision)
        _quiescent(db, eid, source["id"])
        previous_switch = db.execute("""SELECT id FROM learning_mastery_transfers
            WHERE target_binding=%s AND state='switched'""", (source["id"],)).fetchone()
        if previous_switch:
            work.check(undo == previous_switch[0])
        if undo:
            origin = _transfer(db, actor, eid, undo)
            work.check(origin["state"] == "switched" and origin["target_binding"] == source["id"]
                       and _binding(db, origin["source_binding"])["provider"] == target)
        guard = work.one(db, "SELECT * FROM learning_mastery_guards WHERE binding=%s", (source["id"],))
        from . import lesson_presentations

        presentations = current_presentations(db, source)
        for ident in presentations:
            lesson_presentations._current(db, actor, eid, ident, source["action_version"])
        generation = db.execute("""SELECT max(generation)+1 FROM learning_mastery_bindings
            WHERE enrollment=%s""", (eid,)).fetchone()[0]
        tid, bid = uid(), uid()
        # Stage an inaccessible generation. It is never accepted by ordinary lesson routes.
        db.execute("""INSERT INTO learning_mastery_bindings
            (id,enrollment,generation,account_revision,topic,public_state,action_version,status,provider,public_namespace)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'staged',%s,%s)""",
            (bid, eid, generation, actor.revision, Jsonb(source["topic"]), Jsonb(_action(source)),
             source["action_version"] + 1, target, source["public_namespace"] or source["id"]))
        staged = _binding(db, bid)
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,%s,%s,%s,%s,%s)""",
            (bid, _guard_identity(actor, staged, guard["grants"], guard["lesson_tools"]),
             Jsonb(guard["grants"]), guard["token_limit"], guard["scoped"], guard["lesson_tools"]))
        db.execute("""INSERT INTO learning_mastery_exposures(binding,fragment)
            SELECT %s,fragment FROM learning_mastery_exposures WHERE binding=%s""", (bid, source["id"]))
        db.execute("""INSERT INTO learning_mastery_transfers
            (id,enrollment,source_binding,target_binding,account_revision,request_key,fingerprint,
             rollback_of,boundary_version,state,report)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'frozen',%s)""",
            (tid, eid, source["id"], bid, actor.revision, key, fingerprint, undo, version,
             Jsonb({"delta": bool(undo and (version > origin["boundary_version"] + 1
                  or source["action_version"] != origin["report"].get("switchActionVersion"))),
                    "inheritedPresentations": presentations})))
        db.execute("UPDATE learning_enrollments SET frozen=true WHERE id=%s", (eid,))
        db.execute("UPDATE learning_mastery_voice_grants SET closed=true,active_turn=NULL WHERE target_kind='mastery' AND target_id=%s",
                   (eid,))
    return stage(actor, eid, tid)


def _load(actor, eid, tid):
    with connect() as db:
        t = _transfer(db, actor, eid, tid)
        e = _operator(db, actor, eid, lock=False)
        source, target = _binding(db, t["source_binding"]), _binding(db, t["target_binding"])
        work.check(e["frozen"] and e["generation"] == source["generation"]
                   and e["version"] == (t["snapshot"] or {}).get("stateVersion", e["version"]))
        _quiescent(db, eid, source["id"])
        return t, e, source, target


def stage(actor, eid, tid):
    t, _e, source, target = _load(actor, eid, tid)
    if t["state"] == "prepared":
        with connect() as db:
            return read(db, actor, eid, tid)
    phase = "export"
    try:
        if t["snapshot"] is None:
            native = _provider(actor, tid, source, "export").export_state(source["id"])
            phase = "snapshot"
            with connect() as db:
                live = _operator(db, actor, eid)
                snapshot = _snapshot(db, actor, live, source, native).model_dump()
                db.execute("""UPDATE learning_mastery_transfers SET snapshot=%s,checksum=%s,
                    state='frozen',revision=revision+1 WHERE id=%s AND snapshot IS NULL
                    AND state IN ('frozen','paused')""", (Jsonb(snapshot), digest(snapshot), tid))
            t, _e, source, target = _load(actor, eid, tid)
        phase = "snapshot"
        snapshot = MasterySnapshot.model_validate(t["snapshot"])
        work.check(digest(snapshot.model_dump()) == t["checksum"])
        phase = "import"
        imported = _provider(actor, tid, target, "import").import_state(
            target["id"], target["topic"], snapshot.providerState, command_id=tid)
        work.check(imported == snapshot.providerState)
        with connect() as db:
            db.execute("""UPDATE learning_mastery_transfers SET state='prepared',revision=revision+1
                WHERE id=%s AND state IN ('frozen','paused')""", (tid,))
    except (Failure, GuardDenied, ValueError, RuntimeError, OSError) as exc:
        # Exception messages can contain native paths, prompts or credentials.
        # Log only the phase and an allowlisted category.
        category = (
            "authorization" if isinstance(exc, GuardDenied)
            else "service_rejected" if isinstance(exc, Failure)
            else "invalid_state" if isinstance(exc, ValueError)
            else "dependency_io" if isinstance(exc, OSError)
            else "runtime"
        )
        known = {"invalid_source_fragment", "source_changed", "source_unavailable",
                 "lesson_access_denied", "authorization_unavailable", "transfer_unresolved",
                 "dependency_unavailable", "guard_conflict", "lesson_generation_changed",
                 "native_component_missing", "native_transfer_unavailable", "native_transfer_invalid",
                 "deeptutor_installation_unavailable", "deeptutor_revision_mismatch",
                 "invalid_portable_state", "portable_topic_mismatch", "portable_goal_mismatch"}
        if len(exc.args) == 1 and isinstance(exc.args[0], str) and exc.args[0] in known:
            category = exc.args[0]
        log.warning("Mastery transfer %s paused at %s (%s)", tid, phase, category)
        # The same transfer ID resumes staging; no generation is activated.
        with connect() as db:
            db.execute("""UPDATE learning_mastery_transfers SET state='paused',revision=revision+1
                WHERE id=%s AND state IN ('frozen','prepared','paused')""", (tid,))
    with connect() as db:
        return read(db, actor, eid, tid)


def _anchor(db, source, target):
    """Preserve the budget of an outstanding ask_user across generations."""
    state = (source["snapshot"] or {}).get("state") or {}
    if not state.get("active_action"):
        return
    prior = db.execute("""SELECT c.root_turn,t.token_limit FROM learning_mastery_commands c
        JOIN learning_mastery_turns t ON t.id=c.root_turn WHERE c.binding=%s
        AND c.kind='turn' AND c.status='confirmed' ORDER BY c.created DESC,c.id DESC LIMIT 1""",
        (source["id"],)).fetchone()
    work.check(prior)
    root, limit = prior
    spent = db.execute("""SELECT coalesce(sum(used),0) FROM learning_mastery_spend
        WHERE binding=%s AND (root_turn=%s OR root_turn IS NULL)""",
        (source["id"], root)).fetchone()[0]
    work.check(limit > spent)
    limit -= spent
    ident = uid()
    db.execute("INSERT INTO learning_mastery_turns(id,binding,token_limit) VALUES(%s,%s,%s)",
               (ident, target["id"], limit))
    db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,status,root_turn)
        VALUES(%s,%s,'turn',%s,'confirmed',%s)""",
        (ident, target["id"], Jsonb({"purpose": "transfer_anchor"}), ident))


def _action_result(db, tid, key, fingerprint):
    old = db.execute("""SELECT fingerprint,result FROM learning_mastery_transfer_actions
        WHERE transfer=%s AND request_key=%s""", (tid, key)).fetchone()
    if old:
        if old[0] != fingerprint:
            raise Failure(409, "key_conflict")
        return old[1]


def _save_action(db, tid, key, fingerprint, result):
    db.execute("""INSERT INTO learning_mastery_transfer_actions
        (transfer,request_key,fingerprint,result) VALUES(%s,%s,%s,%s)""",
        (tid, key, fingerprint, Jsonb(result)))
    return result


def move(actor, eid, tid, version, key, action):
    if action not in {"commit", "cancel"}:
        raise Failure(422, "invalid_input")
    fingerprint = digest([version, action])
    with connect() as db:
        e = _operator(db, actor, eid)
        t = _transfer(db, actor, eid, tid)
        old = _action_result(db, tid, key, fingerprint)
        if old:
            return old
        work.check(t["revision"] == version and t["state"] in {"frozen", "prepared", "paused"})
        if action == "cancel":
            source = _binding(db, t["source_binding"])
            work.check(e["frozen"] and e["generation"] == source["generation"])
            db.execute("UPDATE learning_mastery_transfers SET state='cancelled',revision=revision+1 WHERE id=%s",
                       (tid,))
            db.execute("UPDATE learning_enrollments SET frozen=false WHERE id=%s", (eid,))
            return _save_action(db, tid, key, fingerprint, read(db, actor, eid, tid))
    if t["state"] != "prepared":
        stage(actor, eid, tid)
    t, _e, source, target = _load(actor, eid, tid)
    work.check(t["state"] == "prepared" and t["snapshot"] and t["checksum"])
    snapshot = MasterySnapshot.model_validate(t["snapshot"])
    work.check(digest(snapshot.model_dump()) == t["checksum"])
    # Both runtimes are read back under transfer-only authority. No model call
    # or write to the active binding is permitted while verifying.
    native = _provider(actor, tid, source, "export").export_state(source["id"])
    restored = _provider(actor, tid, target, "export").export_state(target["id"])
    work.check(native == restored == snapshot.providerState)
    result = _provider(actor, tid, target, "export").read(target["id"])
    from . import mastery

    work.check(result.get("status") in {"ready", "waiting_input"}
               and mastery.valid_map(target["topic"], result.get("state") or {}))
    with connect() as db:
        live = _operator(db, actor, eid)
        t = _transfer(db, actor, eid, tid)
        old = _action_result(db, tid, key, fingerprint)
        if old:
            return old
        source, target = _binding(db, t["source_binding"]), _binding(db, t["target_binding"])
        work.check(t["state"] == "prepared" and live["frozen"]
                   and live["generation"] == source["generation"])
        _quiescent(db, eid, source["id"])
        current = _snapshot(db, actor, live, source, native)
        work.check(current.model_dump() == snapshot.model_dump())
        # Recheck current authority and the pinned Library grants at the switch.
        for b in (source, target):
            g = work.one(db, "SELECT grants FROM learning_mastery_guards WHERE binding=%s", (b["id"],))
            exposed = {r[0] for r in db.execute(
                "SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (b["id"],))}
            mastery_guard._check_grants(actor, [grant for grant, frag in
                zip(g["grants"], mastery_guard._fragments(g["grants"]), strict=True) if frag.key in exposed])
        from . import lesson_presentations, tool_store

        manifest = publication.edition(db, actor, live["edition_id"])["manifest"]
        for ident in t["report"].get("inheritedPresentations", []):
            p = lesson_presentations._get(db, ident)
            ctx = lesson_presentations._unpack(p["context"])
            work.check(ctx.owner == actor.owner and ctx.enrollment == eid
                       and ctx.edition == live["edition_id"]
                       and p["action_id"] == source["public_state"].get("actionId"))
            tool_store.read(db, ctx, p["instance"],
                resolve=lesson_presentations._resolver(actor, manifest, ctx), authorize=lambda *_: True)
        if live["state"].get("attempt"):
            attempt = work.active(db, live, live["state"]["attempt"])
            context = dict(attempt["context"])
            work.check(context.get("binding") == source["id"])
            context["binding"] = target["id"]
            context["transferBindings"] = [*context.get("transferBindings", []), source["id"]]
            db.execute("UPDATE learning_attempts SET context=%s WHERE id=%s",
                       (Jsonb(context), attempt["id"]))
        _anchor(db, source, target)
        boundary = live["state"].get("changeBoundary")
        if boundary:
            work.check(boundary.get("binding") == source["id"])
            held_change = work.one(db, """SELECT * FROM learning_outcome_changes
                WHERE id=%s AND enrollment=%s FOR UPDATE""", (boundary["change"], eid))
            work.check(held_change["generation"] == source["generation"]
                       and held_change["status"] in {"accepted", "pending"}
                       and held_change["revision_phase"] == "committed")
            live["state"].pop("changeBoundary")
        db.execute("""UPDATE learning_mastery_bindings SET snapshot=%s,status=%s
            WHERE id=%s AND status='staged'""",
            (Jsonb({"status": result["status"], "state": result["state"], "events": []}),
             result["status"], target["id"]))
        live["generation"] = target["generation"]
        live["state"]["mastery"] = target["id"]
        live["frozen"] = False
        db.execute("""UPDATE learning_enrollments SET generation=%s,state=%s,frozen=false WHERE id=%s""",
                   (live["generation"], Jsonb(live["state"]), eid))
        invalidated = _rows(db, """UPDATE learning_outcome_changes SET
            status='proposed',version=version+1,lease=NULL,expires=NULL
            WHERE enrollment=%s AND generation=%s AND status IN ('proposed','accepted')
            RETURNING id,version,digest""", (eid, source["generation"]))
        work.event(db, live, "mastery-executor-switch", {"transfer": tid, "generation": live["generation"],
            "changesRequiringReconciliation": invalidated,
            "releasedBoundary": boundary["change"] if boundary else None})
        report = {**t["report"], "verified": True, "switchActionVersion": target["action_version"],
                  "inheritedActionId": source["public_state"].get("actionId")}
        db.execute("""UPDATE learning_mastery_transfers SET state='switched',report=%s,
            revision=revision+1 WHERE id=%s""", (Jsonb(report), tid))
        return _save_action(db, tid, key, fingerprint, read(db, actor, eid, tid))
