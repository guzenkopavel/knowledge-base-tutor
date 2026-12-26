"""Review immutable accepted work independently of the live lesson."""

import logging
from datetime import UTC, datetime

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import appsec, motion, publication, work
from .port import Attempt, Command, Criterion, Observation, Result
from .tool_sources import (
    ASSESSMENT_PLANS,
    AssessmentSources,
    assessment_reference,
)

logger = logging.getLogger(__name__)


def guidance(db, actor, eid):
    """A bounded recommendation from current criterion evidence, never an instruction to grade."""
    from . import progress

    records = progress._read(db, actor)
    record = records.get(eid)
    if not record:
        return None
    sources = list(progress._sources(records, record))
    evidence = sorted((r["observation"], r["revision"], r["status"])
                      for source, permitted in sources for r in source.rows
                      if permitted is None or r["observation"] in permitted)
    if not evidence:
        return None
    goals = progress.score(record.manifest, sources, datetime.now(UTC))
    opened, confirmed = {}, set()
    for goal in goals:
        for skill in goal.criteria:
            cid = skill.criterionId
            if not skill.mandatory:
                continue
            if skill.confirmed:
                confirmed.add(cid)
                continue
            latest = skill.history[-1] if skill.history else None
            reason = (
                "missing_unit" if latest and latest.level == "partial"
                and any(latest.reason.startswith(r) for r in motion.MISSING_UNIT_REASONS) else
                latest.status if latest and latest.status in
                {"assisted", "uncertain", "expired", "revoked"} else
                latest.level if latest and latest.level in {"incorrect", "partial", "unobserved"}
                else "unmapped" if latest else "unobserved"
            )
            opened[cid] = {"criterionId": cid, "action": skill.action,
                           "reasonCode": reason,
                           "assistancePolicy": "unassisted" if skill.independent else "allowed"}
        if goal.evidence == "single-work" and not goal.confirmed and all(
            s.confirmed for s in goal.criteria if s.mandatory
        ):
            for skill in goal.criteria:
                if skill.mandatory:
                    opened[skill.criterionId] = {
                        "criterionId": skill.criterionId, "action": skill.action,
                        "reasonCode": "unmapped",
                        "assistancePolicy": "unassisted" if skill.independent else "allowed",
                    }
    confirmed_goals = {
        gid for gid, goal in zip(record.manifest["goals"], goals, strict=True)
        if goal.confirmed
    }
    eligible_goals = []
    for gid, goal in record.manifest["goals"].items():
        # A confirmed goal can still have a fresh independent variant.
        # Actual freshness and permission are checked when offering and issuing it.
        if not set(goal["prerequisites"]) <= confirmed_goals:
            continue
        if not any(p["goal"] == gid and p["purpose"] == "assess"
                   and p["mandatory"] and not p["assists"]
                   and p["resource"]["objectId"] in ASSESSMENT_PLANS
                   for p in record.manifest["placements"].values()):
            continue
        criteria = sorted(c for c in goal["criteria"] if record.manifest["criteria"][c]["mandatory"])
        if not criteria:
            continue
        eligible_goals.append({"goalId": gid, "criteria": criteria,
                               "prerequisites": sorted(goal["prerequisites"])})
    if not opened and not confirmed:
        return None
    payload = {"openCriteria": [opened[k] for k in sorted(opened)],
               "confirmedCriteria": sorted(confirmed - opened.keys()), "repeatRecommendations": [],
               "confirmedGoals": sorted(confirmed_goals),
               "eligibleGoals": sorted(eligible_goals, key=lambda g: g["goalId"])}
    revision = digest([list(actor.owner), eid, record.enrollment["edition_id"], evidence, payload])
    return {"revision": revision, **payload}


def row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def rows(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchall()


def capture(db, enrollment, boundary, pending):
    """Close a meeting without waiting for a teacher or a reviewer."""
    db.execute(
        """INSERT INTO learning_review_boundaries
        (meeting,enrollment,generation,edition,closed_version,pending_commands)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(meeting) DO NOTHING""",
        (boundary, enrollment["id"], enrollment["generation"], enrollment["edition_id"],
         enrollment["version"] + 1, pending),
    )
    for item in rows(db, """SELECT s.id FROM learning_submissions s
        JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s
        AND s.conditions->>'meetingId'=%s""", (enrollment["id"], boundary)):
        enqueue(db, item["id"])


def _lineage(db, boundary, conditions):
    """Prove a submission belongs to this meeting across executor switches only."""
    generation, binding = conditions.get("generation"), conditions.get("binding")
    revision = conditions.get("accountRevision")
    if (type(generation) is not int or not isinstance(binding, str)
            or type(revision) is not int or conditions.get("editionId") != boundary["edition"]
            or conditions.get("meetingId") != boundary["meeting"]):
        return False
    current = row(db, """SELECT * FROM learning_mastery_bindings
        WHERE enrollment=%s AND generation=%s AND account_revision=%s""",
        (boundary["enrollment"], boundary["generation"], revision))
    enrollment = row(db, "SELECT id,version FROM learning_enrollments WHERE id=%s",
                     (boundary["enrollment"],))
    if not enrollment:
        return False
    while current and current["generation"] > generation:
        transfer = row(db, """SELECT * FROM learning_mastery_transfers
            WHERE enrollment=%s AND target_binding=%s AND account_revision=%s
            AND state='switched'""", (boundary["enrollment"], current["id"], revision))
        if not transfer or not transfer["report"].get("verified"):
            return False
        snapshot = transfer["snapshot"] or {}
        if (digest(snapshot) != transfer["checksum"]
                or snapshot.get("editionId") != boundary["edition"]
                or not _meeting_continues(db, enrollment, snapshot.get("stateVersion"),
                    snapshot.get("course", {}).get("state", {}).get("meeting"), boundary["meeting"])
                or snapshot.get("scope", {}).get("enrollmentId") != boundary["enrollment"]):
            return False
        previous = row(db, """SELECT * FROM learning_mastery_bindings
            WHERE id=%s AND enrollment=%s AND account_revision=%s""",
            (transfer["source_binding"], boundary["enrollment"], revision))
        if not previous or previous["generation"] >= current["generation"]:
            return False
        current = previous
    return bool(current and current["generation"] == generation and current["id"] == binding)


def enqueue(db, submission):
    """Also called when a previously unknown native submission is confirmed."""
    s = row(db, """SELECT s.*,a.enrollment,a.criteria,a.context,a.mode,a.subject_type,
        a.evaluation_ref,a.variant,a.variant_revision,a.family,a.step
        FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
        WHERE s.id=%s""", (submission,))
    if not s:
        return
    c = s["conditions"]
    boundary = row(db, """SELECT * FROM learning_review_boundaries
        WHERE meeting=%s AND enrollment=%s AND edition=%s""",
        (c.get("meetingId"), s["enrollment"], c.get("editionId")))
    if not boundary or not _lineage(db, boundary, c):
        return
    draft = row(db, "SELECT * FROM learning_work WHERE attempt=%s AND revision=%s",
                (s["attempt"], s["work_revision"]))
    work.check(draft and draft["confirmed"])
    from . import presentation_work

    provenance = presentation_work.read(db, s["attempt"], s["work_revision"])
    snapshot = {
        "submission": submission, "attempt": s["attempt"], "workRevision": s["work_revision"],
        "meeting": boundary["meeting"], "generation": boundary["generation"],
        "edition": boundary["edition"], "criteria": s["criteria"],
        "conditions": c, "context": s["context"], "mode": s["mode"],
        "subject": s["subject_type"], "evaluationRef": s["evaluation_ref"],
        "variant": s["variant"], "variantRevision": s["variant_revision"],
        "family": s["family"], "step": s["step"], "parts": draft["parts"],
        "provenance": provenance,
        "lateEvidence": [r["evidence"] for r in rows(db,
            """SELECT evidence FROM learning_review_evidence WHERE submission=%s
            ORDER BY criterion,evidence_digest""", (submission,))],
    }
    fingerprint = digest(snapshot)
    db.execute("""INSERT INTO learning_review_jobs(id,meeting,submission,input_digest,input)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(submission,input_digest) DO NOTHING""",
        (uid(), boundary["meeting"], submission, fingerprint, Jsonb(snapshot)))


def reconcile(db, binding, action_id):
    """Reconcile only registered speech for the original action and submitted work.

    This path never changes the live lesson or creates a delivery authorization.
    Unknown relevance remains uncertain. A late receipt cannot improve a grade.
    """
    from . import assistance
    from .mastery import _public_id

    b = row(db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding,))
    if not b or not isinstance(action_id, str) or not action_id:
        return
    submissions = rows(db, """SELECT s.*,a.criteria,a.context,a.evaluation_ref,e.app_id,e.tenant_id,e.subject_id
        FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
        JOIN learning_enrollments e ON e.id=a.enrollment
        WHERE e.id=%s AND s.conditions->>'binding'=%s AND s.conditions->>'actionId'=%s
        FOR UPDATE OF s""", (b["enrollment"], binding, action_id))
    for submission in submissions:
        conditions = submission["conditions"]
        question = conditions.get("publicQuestionId")
        if not question and conditions.get("questionId"):
            # Older submissions store the provider question ID. Derive only
            # its original public identity under this exact binding.
            question = _public_id(binding, "question", conditions["questionId"])
        revision = conditions.get("accountRevision")
        if (revision != b["account_revision"] or conditions.get("generation") != b["generation"]
                or not isinstance(revision, int)):
            continue
        try:
            actor = authorize(db, submission["app_id"], submission["tenant_id"],
                              submission["subject_id"], revision)
            require(actor, "learn")
        except Failure:
            continue
        # The grant must have existed when this exact work was submitted. The
        # immutable projection digest authenticates its original public text.
        outputs = rows(db, """SELECT o.*,g.scope FROM learning_mastery_voice_outputs o
            JOIN learning_mastery_voice_grants g USING(call_id)
            JOIN sessions se ON se.session_hash=g.session_hash
            JOIN learning_operations op ON op.id=%s
            WHERE g.target_kind='mastery' AND g.target_id=%s AND g.created<=%s
            AND (se.app_id,se.tenant_id,se.subject_id,se.revision)=(%s,%s,%s,%s)
            AND g.scope->>'actionId'=%s AND g.scope->>'generation'=%s
            AND (g.scope->>'version')::bigint <= (op.receipt->>'version')::bigint
            AND o.last_seq>0""",
            (submission["operation"], b["enrollment"], submission["created"], *actor.owner,
             revision, action_id, str(b["generation"])))
        attempt = {"id": submission["attempt"], "criteria": submission["criteria"],
                   "context": submission["context"], "evaluation_ref": submission["evaluation_ref"]}
        eligible = assistance.possible(db, actor, b["enrollment"], attempt)
        changed = False
        for output in outputs:
            snap = output.get("projection_snapshot")
            if not isinstance(snap, dict) or snap.get("actionId") != action_id:
                continue
            fragment, start, length, text = (snap.get(k) for k in
                                              ("fragmentId", "from", "length", "text"))
            if fragment in {action_id, question}:
                continue
            if (not isinstance(fragment, str) or type(start) is not int or type(length) is not int
                    or not isinstance(text, str) or start < 0 or length < 1
                    or start + length > len(text) or not 0 <= output["span_end"] <= length):
                continue
            scope = output["scope"]
            if digest([b["enrollment"], scope["version"], scope["generation"],
                       output["delivery_id"], text[start:start + length]]) != output["content_rev"]:
                continue
            end = start + output["span_end"]
            unknown = not output["terminal"] or output["termination"] == "revoked"
            if end == start and not unknown:
                continue
            spans = assistance.spans(db, actor, b["enrollment"], text,
                                     edition=conditions.get("editionId")) if end > start else None
            for criterion in sorted(eligible):
                span = spans.get(criterion) if spans is not None else None
                if span and end <= span[0] and not unknown:
                    continue
                if spans is not None and criterion not in spans:
                    continue
                confirmed = bool(span and start <= span[0] and end >= span[1])
                evidence = {"call": output["call_id"], "request": output["request_id"],
                    "sequence": output["last_seq"], "fragment": fragment,
                    "from": start, "to": end, "kind": "assisted" if confirmed else "uncertain"}
                help_command = conditions.get("helpSources", {}).get(fragment)
                if isinstance(help_command, str):
                    evidence["helpCommand"] = help_command
                # Repeated cursors for the same issued fragment and conclusion
                # are one fact, even when the transport uses many packets.
                fp = digest([output["call_id"], output["request_id"], fragment,
                             criterion, evidence["kind"]])
                inserted = db.execute("""INSERT INTO learning_review_evidence
                    (id,submission,criterion,evidence_digest,evidence) VALUES(%s,%s,%s,%s,%s)
                    ON CONFLICT(submission,criterion,evidence_digest) DO NOTHING""",
                    (uid(), submission["id"], criterion, fp, Jsonb({**evidence, "criterion": criterion})))
                changed = changed or inserted.rowcount == 1
        if changed:
            enqueue(db, submission["id"])


def claim(db, seconds=120):
    return row(db, """WITH candidate AS (
        SELECT j.id FROM learning_review_jobs j
        JOIN learning_review_boundaries b ON b.meeting=j.meeting
        JOIN learning_enrollments e ON e.id=b.enrollment
        WHERE NOT e.frozen AND j.status IN ('queued','processing','unknown')
        AND (j.expires IS NULL OR j.expires<=clock_timestamp())
        ORDER BY j.created FOR UPDATE OF e,j SKIP LOCKED LIMIT 1)
        UPDATE learning_review_jobs j SET status='processing',lease=%s,
        expires=clock_timestamp()+make_interval(secs=>%s)
        FROM candidate c WHERE j.id=c.id RETURNING j.*""", (uid(), seconds))


def _scope(db, job):
    e = row(db, """SELECT e.* FROM learning_enrollments e JOIN learning_review_boundaries b
        ON b.enrollment=e.id WHERE b.meeting=%s""", (job["meeting"],))
    work.check(e and e["activated"] and not e["frozen"])
    snapshot = job["input"]
    revision = snapshot["conditions"].get("accountRevision")
    work.check(type(revision) is int)
    actor = authorize(db, e["app_id"], e["tenant_id"], e["subject_id"], revision)
    require(actor, "learn")
    work.check(digest(snapshot) == job["input_digest"]
               and snapshot["submission"] == job["submission"])
    boundary = row(db, "SELECT * FROM learning_review_boundaries WHERE meeting=%s", (job["meeting"],))
    work.check(boundary and _lineage(db, boundary, snapshot["conditions"]))
    return actor, e


def _command(actor, enrollment, job, snapshot, parts):
    criteria = snapshot["criteria"]
    condition = snapshot["conditions"]
    assistance = {k: list(v) for k, v in condition.get("assistance", {}).items()}
    for evidence in snapshot.get("lateEvidence", []):
        if evidence["kind"] == "assisted":
            assistance.setdefault(evidence["criterion"], []).append(
                "delivery:" + digest(evidence))
    return Command(
        schemaVersion="2", operationId=job["id"], submissionId=job["submission"],
        scope={"app": actor.app, "tenant": actor.tenant, "subject": actor.subject,
               "enrollmentId": enrollment["id"]},
        generation=snapshot["generation"], editionId=snapshot["edition"],
        stateVersion=0, subjectType=snapshot["subject"],
        attempt=Attempt(attemptId=snapshot["attempt"], stepId=snapshot["step"],
            variantId=snapshot["variant"], variantRevision=snapshot["variantRevision"],
            mode=snapshot["mode"], workRevision=snapshot["workRevision"],
            criteria=[Criterion(criterionId=k, revision=v, assistance=assistance.get(k, []))
                      for k, v in criteria.items()]),
        work=parts, attachmentIds=[], evaluationRef=snapshot["evaluationRef"],
    )


def _answers(s):
    criteria = s["criteria"]
    condition = s["conditions"]
    mapping = condition.get("criterionParts", {})
    parts = s["parts"]
    if len(criteria) == 1 and not mapping:
        nonempty = [k for k, v in parts.items() if v.strip()]
        if len(nonempty) == 1:
            mapping = {next(iter(criteria)): nonempty[0]}
    work.check(set(mapping) <= set(criteria) and set(mapping.values()) <= set(parts))
    answers = {k: parts.get(mapping[k], "") for k in criteria if k in mapping}
    units = motion.issued_units(s["context"], s["variant"], s["variantRevision"], s["subject"])
    for criterion, unit in units.items():
        if mapping.get(criterion) == "criterion:" + criterion:
            answers[criterion] = motion.field_value(answers[criterion], unit)
    # An explicitly transferred interval can answer the stop criterion itself.
    # It never supplies a distance, velocity or explanation on the learner's behalf.
    for criterion, part in mapping.items():
        selected = [t for t in s.get("provenance", {}).get("transfers", [])
                    if t["partId"] == part]
        if criterion != "stop" or answers[criterion].strip() or len(selected) != 1:
            continue
        context = selected[0]["context"]
        interval = context.get("selection", {}).get("interval")
        if context.get("kind") == "motion.linear" and interval and len(interval) == 2:
            answers[criterion] = f"{interval[0]:g} до {interval[1]:g} с"
    return mapping, answers


def _meeting_continues(db, enrollment, start_version, origin, target):
    if origin == target:
        return True
    if type(start_version) is not int or not origin or not target:
        return False
    meeting, closed = origin, False
    for event in rows(db, """SELECT kind,payload FROM learning_events
            WHERE enrollment=%s AND version>%s AND version<=%s
            AND kind IN ('meeting-closed','meeting-resumed') ORDER BY version""",
            (enrollment["id"], start_version, enrollment["version"])):
        if event["kind"] == "meeting-closed":
            if closed or event["payload"].get("meeting") != meeting:
                return False
            closed = True
        else:
            if not closed or not event["payload"].get("meeting"):
                return False
            meeting, closed = event["payload"]["meeting"], False
            if meeting == target:
                return True
    return False


def _presentation_origin(db, enrollment, snapshot, presented):
    """Prove a shared selection belongs to this work across verified switches."""
    condition = snapshot["conditions"]
    binding = condition.get("binding")
    generation = condition.get("generation")
    revision = condition.get("accountRevision")
    if not presented or type(generation) is not int or type(revision) is not int:
        return False
    cursor = row(db, """SELECT * FROM learning_mastery_bindings
        WHERE id=%s AND enrollment=%s AND generation=%s AND account_revision=%s""",
        (binding, enrollment["id"], generation, revision))
    while cursor and cursor["id"] != presented["binding"]:
        transfer = row(db, """SELECT * FROM learning_mastery_transfers
            WHERE enrollment=%s AND target_binding=%s AND account_revision=%s
            AND state='switched'""", (enrollment["id"], cursor["id"], revision))
        if not transfer or not transfer["report"].get("verified"):
            return False
        saved = transfer["snapshot"] or {}
        course = saved.get("course", {})
        state = course.get("state", {})
        if (digest(saved) != transfer["checksum"]
                or saved.get("editionId") != snapshot["edition"]
                or saved.get("scope", {}).get("enrollmentId") != enrollment["id"]
                or not _meeting_continues(db, enrollment, saved.get("stateVersion"),
                                          state.get("meeting"), condition.get("meetingId"))
                or state.get("attempt") != snapshot["attempt"]
                or presented["id"] not in transfer["report"].get("inheritedPresentations", [])
                or not any(p["id"] == presented["id"] and p["binding"] == presented["binding"]
                           for p in course.get("presentations", []))):
            return False
        previous = row(db, """SELECT * FROM learning_mastery_bindings
            WHERE id=%s AND enrollment=%s AND account_revision=%s""",
            (transfer["source_binding"], enrollment["id"], revision))
        if not previous or previous["generation"] >= cursor["generation"]:
            return False
        cursor = previous
    return bool(cursor and cursor["id"] == presented["binding"]
                and presented["context"].get("attemptId") == snapshot["attempt"])


def _native_verdict(snapshot):
    """Return only an overall verdict bound to this exact immutable submission."""
    condition = snapshot["conditions"]
    signal = condition.get("nativeVerdict")
    expected = {"binding": condition.get("binding"), "generation": condition.get("generation"),
                "attemptId": snapshot["attempt"], "workRevision": snapshot["workRevision"],
                "submissionId": snapshot["submission"], "questionId": condition.get("questionId"),
                "pointId": snapshot["context"].get("nativePointId")}
    valid = (isinstance(signal, dict) and all(signal.get(k) == v and v is not None
             for k, v in expected.items()) and isinstance(signal.get("pointId"), str)
             and bool(signal["pointId"]))
    if not valid:
        return None
    result = signal.get("result")
    correct = signal.get("correct")
    if result == "partial" and (correct is None or correct is False):
        return "partial"
    if result in {"correct", "incorrect"} and type(correct) is bool:
        return result if correct == (result == "correct") else None
    if result is None and type(correct) is bool:
        return "correct" if correct else "incorrect"
    return None


def _compare_native(result, snapshot):
    """A native overall verdict can flag disagreement, never establish credit."""
    signal = snapshot["conditions"].get("nativeVerdict")
    if signal is None:
        return result
    verdict = _native_verdict(snapshot)
    if verdict is None:
        affected = {o.criterionId for o in result.observations}
    else:
        incomplete = {o.criterionId for o in result.observations
                      if o.level != "complete" and not o.uncertain}
        uncertain = any(o.uncertain for o in result.observations)
        if (verdict == "correct" and not incomplete) or (
                verdict in {"incorrect", "partial"} and (incomplete or uncertain)):
            return result
        # An overall rejection does not identify which of several parts differed.
        affected = incomplete if verdict == "correct" else {o.criterionId for o in result.observations}
    reason = (" Оценка преподавателя расходится с независимым разбором. Требуется сверка."
              if verdict is not None else " Связь оценки преподавателя требует проверки.")
    observations = [o.model_copy(update={"uncertain": True,
        "reason": o.reason + reason})
        if o.criterionId in affected else o for o in result.observations]
    return result.model_copy(update={"state": "requires_review", "observations": observations})


def _historical_native_verdict(db, snapshot):
    """Read a legacy verdict only from the original confirmed command and bound attempt."""
    condition = snapshot["conditions"]
    stored = condition.get("nativeVerdict")
    if isinstance(stored, dict) and stored.get("result") is not None:
        return _native_verdict(snapshot)
    # Older snapshots recorded a boolean without the native result. In
    # particular, false also represented partial results. Never infer an
    # incorrect verdict from that boolean when the original is unavailable.
    if stored is not None and _native_verdict(snapshot) is None:
        return None
    original = row(db, """SELECT c.payload,c.status,c.binding,b.generation,b.provider,b.snapshot
        FROM learning_submissions s JOIN learning_mastery_commands c ON c.id=s.operation
        JOIN learning_mastery_bindings b ON b.id=c.binding WHERE s.id=%s""",
        (snapshot["submission"],))
    if not original or original["status"] != "confirmed" or original["provider"] != "deeptutor":
        return None
    payload = original["payload"]
    point = snapshot["context"].get("nativePointId")
    question = condition.get("questionId")
    if (not point or not question or original["binding"] != condition.get("binding")
            or original["generation"] != condition.get("generation")
            or payload.get("purpose") != "answer" or payload.get("question_id") != question
            or payload.get("nativePointId") != point or payload.get("attemptId") != snapshot["attempt"]
            or payload.get("workRevision") != snapshot["workRevision"]):
        return None
    attempts = ((original["snapshot"] or {}).get("state") or {}).get("attempts") or []
    matches = [a for a in attempts if isinstance(a, dict) and a.get("question_id") == question
               and a.get("voided") is False and a.get("knowledge_point_id") == point]
    if len(matches) != 1:
        return None
    if stored is not None and any(stored.get(k) != v for k, v in {
        "correct": matches[0].get("correct"),
    }.items()):
        return None
    if matches[0].get("result") not in {"correct", "incorrect", "partial"}:
        return None
    signal = {"binding": original["binding"], "generation": original["generation"],
              "attemptId": snapshot["attempt"], "workRevision": snapshot["workRevision"],
              "submissionId": snapshot["submission"], "questionId": question, "pointId": point,
              "correct": matches[0].get("correct"), "result": matches[0].get("result")}
    return _native_verdict({**snapshot, "conditions": {**condition, "nativeVerdict": signal}})


def visible_native_verdict(db, actor, snapshot):
    """Project a bound verdict only while the original source remains accessible."""
    from services.knowledge_library.auth import Failure as LibraryFailure

    try:
        verdict = _historical_native_verdict(db, snapshot)
        if verdict is None or snapshot["mode"] != "assessment":
            return None
        manifest = publication.edition(db, actor, snapshot["edition"])["manifest"]
        placement_id = snapshot["evaluationRef"]
        placement = {**manifest["placements"][placement_id], "id": placement_id}
        plan = ASSESSMENT_PLANS[placement["resource"]["objectId"]]
        ref = assessment_reference(placement)
        for cid in snapshot["criteria"]:
            AssessmentSources(actor, placement, cid, ref, plan[1])(placement_id, "evaluate")
        return verdict
    except (LibraryFailure, Failure, KeyError, OSError):
        return None


def _evaluate(actor, enrollment, job):
    from .executor import checked_key, gateway

    s = job["input"]
    criteria = s["criteria"]
    condition = s["conditions"]
    mapping, answers = _answers(s)
    command = _command(actor, enrollment, job, s, answers)
    uncertain = set(condition.get("uncertainAssistance", [])) | {
        e["criterion"] for e in s.get("lateEvidence", []) if e["kind"] == "uncertain"
    }
    if s["mode"] != "assessment":
        return command, Result(**{k: getattr(command, k) for k in
            ("scope", "generation", "stateVersion", "editionId", "operationId", "submissionId")},
            schemaVersion="2", state="confirmed", reason="Тренировка.",
            observations=[Observation(**c.model_dump(), part=mapping.get(c.criterionId, c.criterionId),
                level="unobserved", reason="Тренировка не подтверждает навык.",
                uncertain=False) for c in command.attempt.criteria])
    # The pinned edition is resolved with the learner's current access.
    with connect() as db:
        manifest = publication.edition(db, actor, s["edition"])["manifest"]
    motion.issued_units(s["context"], s["variant"], s["variantRevision"], s["subject"],
                        manifest["edition"])
    placement = manifest["placements"].get(s["evaluationRef"])
    work.check(placement and placement["purpose"] == "assess" and placement["mandatory"]
               and not placement["assists"] and placement["goal"] == condition.get("goal"))
    from .lesson_assessment import review_step

    plan = ASSESSMENT_PLANS.get(placement["resource"]["objectId"])
    sid, step = review_step(manifest, s["evaluationRef"])
    work.check(plan and step and sid == s["step"] and set(criteria) == set(step["criteria"])
               and s["variant"] == step["variant"]["id"]
               and s["variantRevision"] == step["variant"]["revision"])
    from . import lesson_presentations, tool_store

    for transfer in s.get("provenance", {}).get("transfers", []):
        with connect() as db:
            presented = lesson_presentations._get(db, transfer["presentationId"])
            work.check(_presentation_origin(db, enrollment, s, presented))
            ctx = lesson_presentations._unpack(presented["context"])
            instance = tool_store.read(
                db, ctx, presented["instance"],
                resolve=lesson_presentations._resolver(actor, manifest, ctx),
                authorize=lambda *_: True,
            )
            work.check(instance["version"] == transfer["presentationVersion"])
    ref = assessment_reference(placement)
    for criterion in criteria:
        AssessmentSources(actor, placement, criterion, ref, plan[1])(ref, "teach")
    key = checked_key(actor, placement, gateway)
    if s["subject"] == "motion.v1":
        result = motion.evaluate(command, key)
    else:
        work.check(key.get("variantId") == s["variant"]
                   and key.get("revision") == s["variantRevision"]
                   and key.get("evaluationRef", s["evaluationRef"]) == s["evaluationRef"])
        result = appsec.evaluate(command, key)
    observations = []
    for item in result.observations:
        cid = item.criterionId
        if cid not in mapping or cid in uncertain:
            item = item.model_copy(update={"level": "unobserved", "uncertain": True,
                "reason": "Не подтверждена связь ответа или доставка помощи."})
        else:
            item = item.model_copy(update={"part": mapping[cid]})
        observations.append(item)
    result = result.model_copy(update={"observations": observations,
        "state": "requires_review" if any(o.uncertain for o in observations) else result.state})
    result = _compare_native(result, s)
    result.verify(command)
    return command, result


def disagreement_evidence(db, submission, criterion, prior):
    """Recheck a disagreement or an obsolete score before resolving it.

    Other uncertainty remains in the independent evaluation. The stored result
    and the recomputed disputed observation must both match the appealed one.
    """
    legacy_appsec = appsec.reviewable_unobserved(criterion, prior)
    if prior.get("assistance") or (prior.get("level") == "unobserved" and not legacy_appsec):
        return None
    job = row(db, """SELECT * FROM learning_review_jobs WHERE submission=%s
        ORDER BY created DESC,id DESC LIMIT 1""", (submission,))
    if not job or job["status"] not in {"review", "complete"} or not job["result"]:
        return None
    snapshot = job["input"]
    if snapshot["mode"] != "assessment" or not _native_verdict(snapshot):
        return None
    if legacy_appsec and snapshot["subject"] != "appsec.v1":
        return None
    if (criterion in snapshot["conditions"].get("uncertainAssistance", [])
            or any(e["criterion"] == criterion for e in snapshot.get("lateEvidence", []))):
        return None
    saved = [o for o in job["result"].get("observations", []) if o["criterionId"] == criterion]
    if len(saved) != 1 or saved[0] != prior:
        return None
    actor, enrollment = _scope(db, job)
    # A teacher-authored part or voice origin needs its own review. A
    # disagreement in grading cannot establish authorship or ASR accuracy.
    from . import reviews

    part = prior["part"]
    parts = reviews._parts(db, snapshot["attempt"], snapshot["workRevision"], enrollment["subject_id"])
    authors = [p for p in parts if p["id"] == part]
    if (len(authors) != 1 or authors[0]["author"] != "learner"
            or part in snapshot.get("provenance", {}).get("origins", {})):
        return None
    independent = {**snapshot, "conditions": {**snapshot["conditions"]}}
    independent["conditions"].pop("nativeVerdict", None)
    _, base = _evaluate(actor, enrollment, {**job, "input": independent})
    if legacy_appsec:
        # Reconstruct only the recorded legacy parser result for this exact
        # observation. The current parser must independently substantiate the
        # replacement from the same pinned learner work below.
        historical = [o.model_copy(update={"level": "unobserved", "uncertain": True,
            "reason": prior["reason"], "reasonCode": prior.get("reasonCode")}) if o.criterionId == criterion else o
            for o in base.observations]
        compared = _compare_native(base.model_copy(update={"observations": historical}), snapshot)
    elif prior.get("uncertain") and snapshot["subject"] == "motion.v1":
        suffix = " Оценка преподавателя расходится с независимым разбором. Требуется сверка."
        if not prior["reason"].endswith(suffix):
            return None
        # Reconstruct only the recorded pre-disagreement observation. The
        # current parser may have corrected its level since the original run.
        historical = [o.model_copy(update={"level": prior["level"], "uncertain": False,
            "reason": prior["reason"][:-len(suffix)]}) if o.criterionId == criterion else o
            for o in base.observations]
        compared = _compare_native(base.model_copy(update={"observations": historical}), snapshot)
    else:
        compared = _compare_native(base, snapshot) if prior.get("uncertain") else base
    original = [o for o in compared.observations if o.criterionId == criterion]
    clean = [o for o in base.observations if o.criterionId == criterion]
    if (len(original) != 1 or len(clean) != 1 or clean[0].uncertain
            or clean[0].assistance or clean[0].level == "unobserved"
            or clean[0].part != prior["part"] or clean[0].revision != prior["revision"]):
        return None
    if prior.get("uncertain") and original[0].model_dump() != prior:
        return None
    if not prior.get("uncertain") and clean[0].level == prior["level"]:
        return None
    return clean[0]


def clarification_source(db, submission, criterion, prior):
    """Locate the immutable learner-owned part eligible for a neutral clarification."""
    if (prior.get("criterionId") != criterion or prior.get("level") != "unobserved"
            or prior.get("uncertain") is not True or prior.get("assistance")):
        return None
    job = row(db, """SELECT * FROM learning_review_jobs WHERE submission=%s
        ORDER BY created DESC,id DESC LIMIT 1""", (submission,))
    if not job or job["status"] not in {"review", "complete"} or not job["result"]:
        return None
    snapshot = job["input"]
    if (snapshot["mode"] != "assessment" or snapshot["subject"] not in {"appsec.v1", "motion.v1"}
            or criterion in snapshot["conditions"].get("uncertainAssistance", [])
            or any(e["criterion"] == criterion for e in snapshot.get("lateEvidence", []))):
        return None
    saved = [o for o in job["result"].get("observations", []) if o["criterionId"] == criterion]
    if saved != [prior]:
        return None
    actor, enrollment = _scope(db, job)
    from . import reviews

    mapping, _ = _answers(snapshot)
    part = prior["part"]
    provenance = snapshot.get("provenance", {})
    if (mapping.get(criterion) != part or part in provenance.get("origins", {})
            or any(t["partId"] == part for t in provenance.get("transfers", []))):
        return None
    parts = reviews._parts(db, snapshot["attempt"], snapshot["workRevision"], enrollment["subject_id"])
    authors = [p for p in parts if p["id"] == part]
    if len(authors) != 1 or authors[0]["author"] != "learner":
        return None
    if criterion == "justification" and snapshot["subject"] == "appsec.v1":
        other = mapping.get("authorship")
        if other and (other in provenance.get("origins", {})
                or snapshot["conditions"].get("assistance", {}).get("authorship")
                or "authorship" in snapshot["conditions"].get("uncertainAssistance", [])
                or any(e["criterion"] == "authorship" for e in snapshot.get("lateEvidence", []))
                or any(p["id"] == other and p["author"] != "learner" for p in parts)):
            return None
    return job, actor, enrollment


def clarification_evidence(db, submission, criterion, prior, clarification):
    """Evaluate only the explicitly confirmed supplement against the original task."""
    if (not isinstance(clarification, dict) or clarification.get("confirmed") is not True
            or not isinstance(clarification.get("text"), str)
            or not 0 < len(clarification["text"].strip()) <= 4000):
        return None
    source = clarification_source(db, submission, criterion, prior)
    if not source:
        return None
    job, actor, enrollment = source
    if clarification.get("author") != enrollment["subject_id"]:
        return None
    snapshot = job["input"]
    conditions = dict(snapshot["conditions"])
    # The original native verdict covers the original answer only.
    conditions.pop("nativeVerdict", None)
    amended = {**snapshot, "conditions": conditions,
               "parts": {**snapshot["parts"], prior["part"]: clarification["text"]}}
    _, result = _evaluate(actor, enrollment, {**job, "input": amended})
    found = [o for o in result.observations if o.criterionId == criterion]
    if (len(found) != 1 or found[0].part != prior["part"] or found[0].revision != prior["revision"]
            or found[0].uncertain or found[0].assistance or found[0].level == "unobserved"):
        return None
    return found[0]


def finish(db, job, command, result):
    """Fence the immutable input and lease, never the current lesson stage/version."""
    result.verify(command)
    current = row(db, """SELECT * FROM learning_review_jobs WHERE id=%s
        AND lease=%s AND expires>clock_timestamp() AND status='processing' FOR UPDATE""",
        (job["id"], job["lease"]))
    work.check(current and current["input_digest"] == digest(job["input"]))
    db.execute("SELECT id FROM learning_submissions WHERE id=%s FOR UPDATE", (current["submission"],))
    latest_evidence = [r["evidence"] for r in rows(db, """SELECT evidence FROM learning_review_evidence
        WHERE submission=%s ORDER BY criterion,evidence_digest""", (current["submission"],))]
    if latest_evidence != current["input"].get("lateEvidence", []):
        # A newer immutable job was enqueued by reconciliation. Do not publish
        # the older, potentially more favorable result in the meantime.
        db.execute("""UPDATE learning_review_jobs SET status='complete',lease=NULL,expires=NULL
            WHERE id=%s AND lease=%s""", (job["id"], job["lease"]))
        return
    actor, enrollment = _scope(db, current)
    _, answers = _answers(current["input"])
    expected = _command(actor, enrollment, current, current["input"], answers)
    work.check(command == expected)
    for item in result.observations:
        existing = row(db, """SELECT o.id,d.revision,d.decision,d.status FROM learning_observations o
            JOIN decision_revisions d ON d.observation=o.id WHERE o.submission=%s AND o.criterion=%s
            ORDER BY d.revision DESC LIMIT 1 FOR UPDATE OF o""",
            (current["submission"], item.criterionId))
        decision = item.model_dump()
        if existing:
            if existing["decision"] == decision and existing["status"] == "current":
                continue
            # Only a new delivery can make an automatically issued decision
            # more conservative. Explicit appeals/revisions retain ownership.
            affected = any(e["criterion"] == item.criterionId
                           for e in current["input"].get("lateEvidence", []))
            appealed = row(db, "SELECT 1 FROM learning_appeals WHERE observation=%s LIMIT 1",
                           (existing["id"],))
            if affected and existing["status"] == "current" and not appealed:
                prior = existing["decision"]
                assisted = sorted(set(prior["assistance"]) | set(decision["assistance"]))
                uncertain = prior["uncertain"] or decision["uncertain"]
                if assisted != sorted(prior["assistance"]) or uncertain != prior["uncertain"]:
                    revised = {**prior, "assistance": assisted, "uncertain": uncertain,
                        "level": "unobserved" if uncertain else prior["level"],
                        "reason": "Поздняя квитанция требует повторной проверки самостоятельности."}
                    db.execute("""INSERT INTO decision_revisions
                        (observation,revision,decision,status,reason) VALUES(%s,%s,%s,'current',%s)""",
                        (existing["id"], existing["revision"] + 1, Jsonb(revised), revised["reason"]))
                    db.execute("UPDATE learning_credits SET stale=true WHERE observation=%s",
                               (existing["id"],))
            continue
        observation = uid()
        db.execute("""INSERT INTO learning_observations(id,submission,criterion,revision,observation)
            VALUES(%s,%s,%s,%s,%s)""",
            (observation, current["submission"], item.criterionId, item.revision, Jsonb(decision)))
        db.execute("""INSERT INTO decision_revisions(observation,revision,decision,status,reason)
            VALUES(%s,1,%s,'current',%s)""", (observation, Jsonb(decision), item.reason))
        if (item.level == "complete" and not item.uncertain and not item.assistance
                and command.attempt.mode == "assessment"):
            db.execute("""INSERT INTO learning_credits(observation,revision,enrollment,criterion)
                VALUES(%s,1,%s,%s)""",
                (observation, command.scope.enrollmentId, item.criterionId))
    status = "review" if result.state != "confirmed" else "complete"
    db.execute("""UPDATE learning_review_jobs SET status=%s,result=%s,lease=NULL,expires=NULL
        WHERE id=%s AND lease=%s""", (status, Jsonb(result.model_dump()), job["id"], job["lease"]))


def run(job):
    with connect() as db:
        actor, enrollment = _scope(db, job)
    command, result = _evaluate(actor, enrollment, job)
    # Re-read the approved source and evaluator permission before publishing.
    if job["input"]["mode"] == "assessment":
        _, checked = _evaluate(actor, enrollment, job)
        work.check(checked == result)
    with connect() as db:
        finish(db, job, command, result)


def tick():
    from services.knowledge_library.auth import Failure as LibraryFailure

    with connect() as db:
        job = claim(db)
    if not job:
        return False
    try:
        run(job)
    except (Failure, LibraryFailure, OSError, ValueError, KeyError, TypeError) as exc:
        # A revoked grant or invalid binding needs review. Only unavailable
        # dependencies are retried, always against the same immutable work.
        retryable = isinstance(exc, OSError) or getattr(exc, "status", 0) >= 500
        status = "unknown" if retryable else "review"
        # Record operational metadata only. Exception messages may contain
        # source material or learner work.
        logger.warning("meeting_review_failed job=%s status=%s error_type=%s http_status=%s",
                       job["id"], status, type(exc).__name__, getattr(exc, "status", None))
        with connect() as db:
            db.execute("""UPDATE learning_review_jobs SET status=%s,lease=NULL,result=%s,
                expires=CASE WHEN %s='unknown' THEN clock_timestamp()+interval '30 seconds' END
                WHERE id=%s AND lease=%s AND status='processing'""",
                (status, Jsonb({"reasonCode": "dependency_unavailable" if retryable else "review_required"}),
                 status, job["id"], job["lease"]))
        return True
    return True


if __name__ == "__main__":
    import time

    import psycopg

    while True:
        try:
            if not tick():
                time.sleep(1)
        except psycopg.OperationalError:
            time.sleep(3)


def index(db, actor, eid):
    work.owner(db, actor, eid, write=False)
    return {"meetingIds": [r["meeting"] for r in rows(db,
        "SELECT meeting FROM learning_review_boundaries WHERE enrollment=%s ORDER BY created DESC",
        (eid,))]}


def _retryable(db, job):
    """Only a failed evaluation with no published observations can be retried."""
    return (job["status"] == "review"
            and job["result"] == {"reasonCode": "review_required"}
            and not row(db, "SELECT 1 FROM learning_observations WHERE submission=%s LIMIT 1",
                        (job["submission"],)))


def retry(db, actor, eid, meeting, version, key, data, fingerprint):
    from . import session

    def apply():
        # Same lock order as claim: enrollment before job. A frozen transfer
        # must finish or cancel before any review can be restarted.
        enrollment = work.owner(db, actor, eid)
        work.check(not enrollment["frozen"])
        boundary = row(db, """SELECT * FROM learning_review_boundaries
            WHERE meeting=%s AND enrollment=%s""", (meeting, eid))
        work.check(boundary and boundary["closed_version"] == version)
        job = row(db, """SELECT * FROM learning_review_jobs
            WHERE meeting=%s AND submission=%s ORDER BY created DESC,id DESC LIMIT 1
            FOR UPDATE""", (meeting, data["submissionId"]))
        work.check(job and _retryable(db, job))
        _scope(db, job)
        db.execute("""UPDATE learning_review_jobs SET status='queued',lease=NULL,expires=NULL
            WHERE id=%s AND status='review'""", (job["id"],))
        return {"resourceId": job["submission"], "version": version,
                "revision": version, "state": "confirmed"}

    return session.receipt(db, actor, key, fingerprint, apply)


def view(db, actor, eid, meeting):
    work.owner(db, actor, eid, write=False)
    boundary = row(db, """SELECT * FROM learning_review_boundaries
        WHERE meeting=%s AND enrollment=%s""", (meeting, eid))
    if not boundary:
        raise Failure()
    manifest = publication.edition(db, actor, boundary["edition"])["manifest"]
    submissions = []
    for item in rows(db, """SELECT DISTINCT ON (j.submission) j.*,s.attempt,s.work_revision
        FROM learning_review_jobs j JOIN learning_submissions s ON s.id=j.submission
        WHERE j.meeting=%s ORDER BY j.submission,j.created DESC,j.id DESC""", (meeting,)):
        criteria = []
        for cid, rev in item["input"]["criteria"].items():
            decision = row(db, """SELECT d.* FROM learning_observations o
                JOIN decision_revisions d ON d.observation=o.id
                WHERE o.submission=%s AND o.criterion=%s ORDER BY d.revision DESC LIMIT 1""",
                (item["submission"], cid))
            value = decision["decision"] if decision else None
            if decision and decision["status"] != "current":
                status = decision["status"]
            elif value and value["uncertain"]:
                status = "uncertain"
            elif item["input"]["mode"] != "assessment":
                status = "training"
            elif value and value["assistance"]:
                status = "needs_fresh"
            elif value and value["level"] == "complete":
                status = "confirmed"
            elif value:
                status = "needs_fresh"
            else:
                status = "pending"
            numeric = None
            if (item["input"]["subject"] == "motion.v1" and cid == "mean-speed"
                    and value and value["level"] == "partial" and decision["status"] == "current"):
                mapping, _ = _answers(item["input"])
                entered = item["input"]["parts"].get(mapping.get(cid), "").strip()
                try:
                    _number, unit = motion.parse(entered)
                    if not unit:
                        from services.knowledge_library.auth import (
                            Failure as LibraryFailure,
                        )

                        placement_id = item["input"]["evaluationRef"]
                        placement = {**manifest["placements"][placement_id], "id": placement_id}
                        plan = ASSESSMENT_PLANS[placement["resource"]["objectId"]]
                        ref = assessment_reference(placement)
                        try:
                            AssessmentSources(actor, placement, cid, ref, plan[1])(
                                placement["id"], "evaluate")
                        except LibraryFailure:
                            pass
                        else:
                            numeric = entered
                except (ValueError, ZeroDivisionError, KeyError, Failure):
                    pass
            criteria.append({"criterionId": cid,
                "title": manifest["criteria"].get(cid, {}).get("action", cid),
                "criterionRevision": rev,
                "decisionRevision": decision["revision"] if decision else None,
                "level": value["level"] if value else None, "status": status,
                "numericValue": numeric, "unitRequired": numeric is not None,
                "reason": decision["reason"] if decision else None,
                "nextStep": ("Предложить новую самостоятельную пробу." if status in
                    {"needs_fresh", "uncertain", "revoked", "disputed"} else None)})
        verdict = None
        if (criteria and all(c["decisionRevision"] is not None and c["status"] not in
                             {"revoked", "disputed", "superseded"} for c in criteria)
                and item["input"]["mode"] == "assessment"):
            native = _historical_native_verdict(db, item["input"])
            if native is not None:
                # A stored verdict does not authorize disclosure after source revocation.
                from services.knowledge_library.auth import Failure as LibraryFailure

                try:
                    placement_id = item["input"]["evaluationRef"]
                    placement = {**manifest["placements"][placement_id], "id": placement_id}
                    plan = ASSESSMENT_PLANS[placement["resource"]["objectId"]]
                    ref = assessment_reference(placement)
                    for cid in item["input"]["criteria"]:
                        AssessmentSources(actor, placement, cid, ref, plan[1])(placement_id, "evaluate")
                except (LibraryFailure, Failure, KeyError, OSError):
                    pass
                else:
                    verdict = native
        submissions.append({"submissionId": item["submission"], "attemptId": item["attempt"],
            "workRevision": item["work_revision"], "status": item["status"],
            "canRetry": _retryable(db, item), "nativeVerdict": verdict, "criteria": criteria})
    pending = []
    for ident in boundary["pending_commands"]:
        command = row(db, "SELECT status FROM learning_mastery_commands WHERE id=%s", (ident,))
        if command and command["status"] in {"queued", "sent", "unknown", "review"}:
            pending.append(command["status"])
    return {"meetingId": meeting, "revision": boundary["closed_version"],
            "submissions": submissions, "pending": pending,
            "status": "unknown" if pending or any(s["status"] == "unknown" for s in submissions)
            else "review" if any(s["status"] == "review" for s in submissions)
            else "queued" if any(s["status"] in {"queued", "processing"} for s in submissions)
            else "complete"}
