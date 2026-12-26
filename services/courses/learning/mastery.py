"""Courses ownership, dispatch and delivery for a DeepTutor-led enrollment.

The provider owns the pedagogical path. All provider I/O happens after commit.
An expired dispatched lease permits reconciliation only.
"""

import logging
import os
import re
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid5

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import release, work

log = logging.getLogger(__name__)


def selected(edition, db=None, actor=None):
    explicit = edition in {
        value.strip()
        for value in os.getenv("COURSES_DEEPTUTOR_EDITIONS", "").split(",")
        if value.strip()
    }
    # The authoring switch controls new drafts. Published and personal outlines
    # retain their executor even when authoring is disabled.
    if explicit or not db or not actor:
        return explicit
    if db.execute("""SELECT 1 FROM learning_edition_executors
        WHERE app_id=%s AND tenant_id=%s AND edition=%s AND executor='deeptutor'""",
        (*actor.scope, edition)).fetchone():
        return True
    if outline(db, actor, edition) is not None:
        return True
    # Static pilot editions already used by this tenant retain their executor
    # even if the deployment's opt-in list is later removed.
    return db.execute("""SELECT 1 FROM learning_enrollments e
        JOIN learning_mastery_bindings b ON b.enrollment=e.id
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.edition_id=%s
          AND e.executor='deeptutor' LIMIT 1""", (*actor.scope, edition)).fetchone() is not None


def outline(db, actor, edition):
    if edition.startswith("personal-outcome-"):
        row = db.execute(
            """SELECT outline FROM learning_personal_editions WHERE id=%s
            AND app_id=%s AND tenant_id=%s AND subject_id=%s""",
            (edition, *actor.owner),
        ).fetchone()
        return row[0] if row else None
    if edition.startswith("personal-"):
        row = db.execute(
            """SELECT id FROM learning_previews WHERE id=%s AND app_id=%s AND tenant_id=%s
                             AND subject_id=%s AND report->'readiness' IS NOT NULL""",
            (edition, *actor.owner),
        ).fetchone()
        if not row:
            return None
        from .authoring_jobs import outline_for

        return outline_for(db, edition)
    row = db.execute(
        """SELECT outline,preview FROM learning_mastery_editions
                         WHERE app_id=%s AND tenant_id=%s AND edition=%s""",
        (*actor.scope, edition),
    ).fetchone()
    if not row:
        return None
    result = row[0]
    if "source_bindings" not in result:
        from .authoring_jobs import source_bindings

        result["source_bindings"] = source_bindings(db, row[1])
    return result


def bind(db, actor, enrollment, manifest):
    """Called in the enrollment transaction, including programme transfers."""
    release.require_deeptutor()
    ident = uid()
    topic = {
        "title": manifest["title"],
        "description": manifest["title"],
        "objectives": [
            {
                "id": key,
                "title": goal["title"],
                "description": ". ".join(
                    manifest["criteria"][c]["action"] for c in goal["criteria"]
                )
                or goal["title"],
            }
            for key, goal in manifest["goals"].items()
        ],
    }
    authored = outline(db, actor, enrollment["edition_id"])
    from .authoring_jobs import order, visuals

    if authored and not authored.get("static_outline"):
        if authored.get("outline_digest"):
            work.check(
                authored["outline_digest"]
                == digest({k: v for k, v in authored.items() if k != "outline_digest"})
            )
        work.check({o["id"] for o in authored["objectives"]} == set(manifest["goals"]))
        proposals = dict(authored.get("proposals", {}))
        authored_sources = {}
        for objective in authored["objectives"]:
            goal = manifest["goals"][objective["id"]]
            authored_sources[objective["id"]] = objective.get("source_refs", [])
            if "proposals" not in authored:
                # Read previously published outlines without changing their history.
                _, separator, proposal = objective["description"].partition(
                    "\nПредложение преподавателя: "
                )
                if separator and proposal:
                    proposals[objective["id"]] = proposal
            objective["description"] = ". ".join(
                manifest["criteria"][c]["action"] for c in goal["criteria"]
            )
        topic = authored
        topic["proposals"] = proposals
        topic["authored_sources"] = authored_sources
        topic["authored_digests"] = authored.get("source_digests", {})
    else:
        for o in topic["objectives"]:
            o["prerequisite_ids"] = manifest["goals"][o["id"]]["prerequisites"]
            o["required_visual_tasks"] = visuals(manifest, o["id"])
        if authored:
            for key in ("learner_context", "personal_order"):
                if key in authored:
                    topic[key] = authored[key]
    topic["title"] = manifest["title"]
    topic["description"] = manifest["title"]
    if topic.get("learner_context"):
        import json

        topic["description"] += "\nКонтекст ученика: " + json.dumps(
            topic["learner_context"], ensure_ascii=False, separators=(",", ":")
        )
        topic["teaching_language"] = (
            topic["learner_context"].get("languages") or {}
        ).get("explanation") or "ru"
    entry = manifest["steps"][manifest["entry"]]["placements"]
    preferred = next(
        (
            manifest["placements"][p]["goal"]
            for p in entry
            if p in manifest["placements"]
        ),
        None,
    )
    personal_order = topic.get("personal_order")
    if personal_order:
        by_id = {o["id"]: o for o in topic["objectives"]}
        work.check(
            set(personal_order) == set(by_id) and len(personal_order) == len(by_id)
        )
        done = set()
        for key in personal_order:
            work.check(set(by_id[key].get("prerequisite_ids", [])) <= done)
            done.add(key)
        topic["objectives"] = [by_id[key] for key in personal_order]
    else:
        topic["objectives"] = order(topic["objectives"], {preferred})
    db.execute(
        "UPDATE learning_enrollments SET executor='deeptutor' WHERE id=%s",
        (enrollment["id"],),
    )
    enrollment["executor"] = "deeptutor"
    db.execute(
        """INSERT INTO learning_mastery_bindings
        (id,enrollment,generation,account_revision,topic) VALUES(%s,%s,%s,%s,%s)""",
        (
            ident,
            enrollment["id"],
            enrollment["generation"],
            actor.revision,
            Jsonb(topic),
        ),
    )
    db.execute(
        """INSERT INTO learning_mastery_commands(id,binding,kind,payload)
        VALUES(%s,%s,'create','{}')""",
        (uid(), ident),
    )
    enrollment["stage"] = "mastery"
    enrollment["state"] = {
        "mastery": ident,
        "meeting": uid(),
        "reason": "Подготовка занятия.",
    }
    work.event(db, enrollment, "mastery-bound", {"binding": ident})


def binding(db, actor, eid, *, lock=False):
    e = work.owner(db, actor, eid, write=lock)
    work.check(e["executor"] == "deeptutor" and not e["frozen"])
    b = work.one(
        db,
        """SELECT * FROM learning_mastery_bindings
        WHERE enrollment=%s AND generation=%s"""
        + (" FOR UPDATE" if lock else ""),
        (eid, e["generation"]),
    )
    return e, b


def _can_start_diagnostic(e, b):
    state = (b["snapshot"] or {}).get("state") or {}
    return bool(
        b["status"] in {"ready", "waiting_input", "rejected"}
        and state.get("map")
        and state.get("active_module_id")
        and not state.get("pending_question")
        and not state.get("active_action")
        and not e["state"].get("attempt")
        and not e["state"].get("changeBoundary")
        and not e["state"].get("meetingClosed")
        and e["stage"] != "paused"
    )


def _unverified_answer(db, e, b):
    """Find only the current work's last answer lacking a submission."""
    attempt = e["state"].get("attempt")
    question = b["public_state"].get("questionId")
    if not attempt or not question:
        return None
    return db.execute(
        """SELECT c.id,c.payload FROM learning_mastery_commands c
        JOIN learning_attempts a ON a.id::text=c.payload->>'attemptId'
        WHERE c.binding=%s AND c.kind='turn' AND c.payload->>'purpose'='answer'
          AND c.payload->>'attemptId'=%s AND c.payload->>'publicQuestionId'=%s
          AND c.status IN ('review','confirmed') AND NOT a.closed
          AND NOT EXISTS (SELECT 1 FROM learning_submissions s WHERE s.attempt=a.id)
          AND NOT EXISTS (SELECT 1 FROM learning_mastery_events ev WHERE ev.binding=c.binding
                          AND ev.event_id='answer-clarified:' || c.id)
        ORDER BY c.created DESC,c.id DESC LIMIT 1""",
        (b["id"], attempt, question),
    ).fetchone()


def _answer_structure(modules):
    """Keep the map's semantics while allowing ordinary mastery updates."""
    if not isinstance(modules, list):
        return None
    try:
        return [
            {
                **module,
                "knowledge_points": [
                    {k: v for k, v in point.items() if k not in {"status", "mastery"}}
                    for point in module["knowledge_points"]
                ],
            }
            for module in modules
        ]
    except (KeyError, TypeError, AttributeError):
        return None


def _answer_proven(payload, state, binding, *, require_pending=True, command_id=None):
    question = payload.get("question_id")
    issued = ((binding.get("snapshot") or {}).get("state") or {})
    pending = issued.get("pending_question") or {}
    point = payload.get("nativePointId") or pending.get("knowledge_point_id")
    revision = payload.get("nativePathRevision", issued.get("path_revision"))
    if (not question or not point
            or require_pending and (pending.get("question_id") != question
                                    or pending.get("knowledge_point_id") != point)
            or type(revision) is not int or issued.get("path_revision") != revision
            or not any(p.get("id") == point for m in issued.get("map", [])
                       for p in m.get("knowledge_points", []))):
        return False
    current_revision = state.get("path_revision")
    if type(current_revision) is not int:
        return False
    if current_revision != revision:
        transition = state.get("answer_transition") or {}
        original_structure = _answer_structure(issued.get("map"))
        if (not command_id or not isinstance(transition, dict)
            or transition.get("command_id") != str(command_id)
            or transition.get("question_id") != question
            or transition.get("point_id") != point
            or type(transition.get("from_revision")) is not int
            or type(transition.get("to_revision")) is not int
            or transition.get("from_revision") != revision
            or transition.get("to_revision") != current_revision
            or current_revision <= revision
            or original_structure is None
            or original_structure != _answer_structure(state.get("map"))):
            return False
    attempts = state.get("attempts")
    if not isinstance(attempts, list) or not all(isinstance(a, dict) for a in attempts):
        return False
    matches = [a for a in attempts if a.get("question_id") == question and a.get("voided") is not True]
    if len(matches) != 1:
        return False
    answer = matches[0]
    if answer.get("voided") is not False or answer.get("knowledge_point_id") != point:
        return False
    # Portable receipts are independently evaluated against the pinned Courses
    # rubric. Native DeepTutor cards require an actual grade.
    verdict = answer.get("result")
    if verdict is not None and verdict not in ("correct", "incorrect", "partial"):
        return False
    return (binding.get("provider") == "portable" or type(answer.get("correct")) is bool
            or isinstance(verdict, str) and verdict in {"correct", "incorrect", "partial"})


def _answer_clarification(payload, result):
    receipt = result.get("answer_receipt") or {}
    return (receipt.get("status") == "clarification"
            and receipt.get("question_id") == payload.get("question_id")
            and bool(payload.get("question_id"))
            and bool((result.get("state") or {}).get("active_action")))


def _answer_rejection(payload, result, binding):
    receipt = result.get("answer_receipt") or {}
    pending = (((binding.get("snapshot") or {}).get("state") or {}).get("pending_question") or {})
    return (result.get("status") == "requires_review"
            and receipt.get("status") == "rejected"
            and bool(payload.get("question_id"))
            and receipt.get("question_id") == payload["question_id"] == pending.get("question_id")
            and not any(a.get("question_id") == payload["question_id"] and a.get("voided") is not True
                        for a in (result.get("state") or {}).get("attempts", [])
                        if isinstance(a, dict)))


def _rejected_answer(db, e, b):
    if b["status"] != "requires_review":
        return None
    unresolved = _unverified_answer(db, e, b)
    if not unresolved:
        return None
    command = unresolved[0]
    return db.execute("""SELECT 1 FROM learning_mastery_events
        WHERE binding=%s AND event_id=%s AND type='answer_rejected'
        AND NOT EXISTS (SELECT 1 FROM learning_mastery_commands
            WHERE binding=%s AND status IN ('queued','sent','unknown'))""",
        (b["id"], "answer-rejected:" + command, b["id"])).fetchone()


def _has_prompt_line(text, prompt):
    """Match a whole prompt within the same teacher turn, including legacy copies."""
    prompt = prompt.strip()
    if not prompt:
        return False
    lines = [line.strip() for line in text.splitlines()]
    wanted = [line.strip() for line in prompt.splitlines()]
    return any(lines[i : i + len(wanted)] == wanted for i in range(len(lines)))


def _prompt_suffix(text, prompt):
    """An exact final sentence, with a sentence boundary before it."""
    text, prompt = text.rstrip(), prompt.strip()
    if not prompt or not text.endswith(prompt):
        return False
    prefix = text[:-len(prompt)]
    return not prefix or (prefix[-1].isspace() and prefix.rstrip().endswith((".", "!", "?", "…")))


def _can_ask_help(db, actor, e, b):
    from . import release

    if b["provider"] != "deeptutor" or not release.deeptutor_live():
        return False
    if (e["stage"] == "paused" or e["state"].get("meetingClosed") or e["state"].get("changeBoundary")
        or b["status"] not in {"ready", "waiting_input", "rejected"}
        or not b["public_state"].get("actionId")):
        return False
    state = (b["snapshot"] or {}).get("state") or {}
    if not (state.get("active_action") or state.get("pending_question") or state.get("text_prompt")):
        return False
    if not e["state"].get("attempt"):
        return True
    from . import training_consent

    try:
        return training_consent.allowed(db, actor, b, work.active(db, e, e["state"]["attempt"]))
    except Failure:
        return False


def _structured_answers(db, actor, binding, attempt):
    """Keep issued fields editable when the learner explicitly converts to practice."""
    if attempt["mode"] == "assessment":
        return True
    if attempt["mode"] != "training" or attempt["context"].get("previousMode") != "assessment":
        return False
    from . import training_consent

    try:
        return training_consent.allowed(db, actor, binding, attempt)
    except Failure:
        return False


def _display_signature(binding, version, message):
    return digest([binding, version, message["id"], message.get("actionId"), message["text"]])


def _display_verified(binding, version, message, checks):
    check = checks.get(message["id"]) if isinstance(checks, dict) else None
    return bool(isinstance(check, dict) and type(check.get("version")) is int
                and 0 <= check["version"] <= version
                and check.get("digest") == _display_signature(binding, check["version"], message))


def _public_message(message, language, *, verified=False):
    """Project unverified display claims without altering the stored transcript."""
    if message["role"] != "teacher":
        return message
    from ..engine.deeptutor.display_claims import display_claim_projection
    from .presentation import safe_teacher_text, unsafe_teacher_content

    # Transcript messages have no durable message-to-presentation receipt link.
    # A shared action ID alone cannot establish that this message's claim is true.
    text = safe_teacher_text(message["text"])
    if not text and unsafe_teacher_content(message["text"]):
        text = ("Техническое содержимое сообщения скрыто."
                if str(language).startswith("ru") else "Technical content in this message was hidden.")
    if not verified:
        text = display_claim_projection(text, [], "ru" if str(language).startswith("ru") else "en")
    return {**message, "text": text}


def _merge_teacher_fragments(transcript, old_public, public_state, checked_messages, checked_fragments):
    """Merge a provider result without extending trust across separate results."""
    prior_ids = {m["id"] for m in transcript}
    previous_fragments = {m["id"] for m in old_public.get("messages", [])}
    fragments = [m for m in public_state["messages"] if m["id"] not in previous_fragments]
    turns = dict(old_public.get("transcriptTurns", {}))
    for m in transcript:
        turn = public_state["messageTurns"].get(m["id"])
        if turn and m["role"] == "teacher":
            turns.setdefault(turn, m["id"])
    for fragment in fragments:
        turn = public_state["messageTurns"][fragment["id"]]
        message_id = turns.get(turn)
        if message_id:
            # A receipt covering one result does not cover a later result's
            # combined text. Fall back to the conservative public projection.
            if message_id in prior_ids or fragment["id"] not in checked_fragments:
                checked_messages.discard(message_id)
            next(m for m in transcript if m["id"] == message_id)["text"] += fragment["text"]
        else:
            turns[turn] = fragment["id"]
            if fragment["id"] in checked_fragments:
                checked_messages.add(fragment["id"])
            transcript.append({"id": fragment["id"], "role": "teacher", "text": fragment["text"],
                               "actionId": public_state["actionId"]})
    return turns


def public(db, actor, eid):
    from . import lesson_presentations
    from .explanation_review import withdrawn
    from .presentation import safe_teacher_text

    e = work.owner(db, actor, eid, write=False)
    if e["frozen"]:
        b = work.one(db, """SELECT * FROM learning_mastery_bindings
            WHERE enrollment=%s AND generation=%s""", (eid, e["generation"]))
        return {"canTransfer": "transfer" in authorize(db, *actor.owner, actor.revision).grants,
                "generation": b["generation"], "version": b["action_version"], "status": "frozen",
                "actionId": None, "questionId": None, "prompt": "", "parts": [], "options": [],
                "messages": [], "delivery": [], "draft": None}
    e, b = binding(db, actor, eid)
    removed = withdrawn(db, b["id"])
    prompt = safe_teacher_text(b["public_state"].get("prompt", ""))
    transcript = _transcript(b["public_state"])
    if (
        (b["snapshot"] or {}).get("state", {}).get("text_prompt")
        and transcript
        and transcript[-1]["role"] == "teacher"
        and _has_prompt_line(safe_teacher_text(transcript[-1]["text"]), prompt)
    ):
        prompt = ""
    saved = None
    if e["state"].get("attempt") and b["public_state"].get("questionId"):
        a = work.active(db, e, e["state"]["attempt"])
        if a["work_revision"]:
            parts = work.one(
                db,
                "SELECT parts FROM learning_work WHERE attempt=%s AND revision=%s",
                (a["id"], a["work_revision"]),
            )["parts"]
            saved = {
                "revision": a["work_revision"],
                "text": parts.get("answer", ""),
                "answers": {k: v for k, v in parts.items() if k != "answer" and not k.startswith("criterion:")},
                "criterionAnswers": {k.removeprefix("criterion:"): v for k, v in parts.items()
                                     if k.startswith("criterion:")},
            }
            from . import presentation_work

            saved.update(
                presentation_work.public(
                    presentation_work.read(db, a["id"], a["work_revision"])
                )
            )
    result = {
        "canTransfer": "transfer" in authorize(db, *actor.owner, actor.revision).grants,
        "canAskHelp": _can_ask_help(db, actor, e, b),
        "canStartDiagnostic": _can_start_diagnostic(e, b),
        "canAnswerText": bool(
            _can_start_diagnostic(e, b)
            and ((b["snapshot"] or {}).get("state") or {}).get("text_prompt")
            and not b["public_state"].get("questionId")
        ),
        "diagnosticNotice": b["public_state"].get("diagnosticNotice"),
        "assessmentCriteria": [],
        "generation": b["generation"],
        "version": b["action_version"],
        "status": b["status"],
        "actionId": b["public_state"].get("actionId"),
        "questionId": b["public_state"].get("questionId"),
        "prompt": prompt,
        "parts": [{**part, "prompt": safe_teacher_text(part.get("prompt", ""))}
                  for part in b["public_state"].get("parts", [])],
        "options": b["public_state"].get("options", []),
        "messages": [
            projected for m in transcript
            if (m["role"] != "teacher" or m["id"] not in removed)
            and (projected := _public_message(m, b["topic"].get("teaching_language", "ru"),
                verified=_display_verified(b["id"], b["action_version"], m,
                                           b["public_state"].get("displayChecks"))))["text"]
        ],
        "draft": saved,
        "recoveryDraft": e["state"].get("recoveryDraft"),
        "recoverable": False,
        "canReconcilePresentation": bool(
            not e["state"].get("attempt")
            and e["stage"] != "paused"
            and not e["state"].get("changeBoundary")
            and lesson_presentations.legacy_training_candidate(db, b)
        ),
        "canRestartRejectedAnswer": bool(release.writable() and release.deeptutor_live()
                                         and _rejected_answer(db, e, b)),
        "blockedGoals": [
            o["title"] + " · " + o["reason"]
            for o in b["topic"].get("blocked_objectives", [])
        ],
        "delivery": [
            {
                "deliveryId": row[0],
                "sequence": row[1],
                "actionId": row[2],
                "kind": row[3],
                "fragmentId": row[4],
                "from": row[5],
                "to": row[6],
                "channel": row[7],
            }
            for row in db.execute(
                """SELECT delivery_id,sequence,action_id,kind,fragment_id,from_offset,to_offset,channel
                FROM learning_mastery_delivery WHERE binding=%s ORDER BY delivery_id,sequence""",
                (b["id"],),
            )
        ],
    }
    if e["state"].get("attempt") and not e["state"].get("meetingClosed"):
        a = work.active(db, e, e["state"]["attempt"])
        if _structured_answers(db, actor, b, a):
            from . import motion, publication

            manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
            units = motion.issued_units(a["context"], a["variant"], a["variant_revision"],
                                       a["subject_type"], manifest["edition"])
            result["assessmentCriteria"] = [
                {"id": k, "title": manifest["criteria"][k]["action"],
                 "unit": units.get(k)}
                for k in a["criteria"] if k in manifest["criteria"]
            ]
    last = db.execute(
        """SELECT c.kind,c.payload->>'purpose',c.status,o.data->>'reason'
        FROM learning_mastery_commands c
        JOIN learning_operations op ON op.id=c.id
        LEFT JOIN learning_mastery_events o ON o.binding=c.binding
          AND o.event_id='course-outcome:' || c.id AND o.type='command_outcome'
        WHERE c.binding=%s AND c.kind IN ('turn','help')
        ORDER BY c.created DESC,c.id DESC LIMIT 1""",
        (b["id"],),
    ).fetchone()
    deferred = lesson_presentations.question_deferred(db, e, b)
    result["questionDeferred"] = deferred
    if deferred:
        raw_prompt = b["public_state"].get("prompt", "").strip()
        action = b["public_state"].get("actionId")
        question = b["public_state"].get("questionId")
        result.update(questionId=None, prompt="", parts=[], options=[], draft=None,
                      assessmentCriteria=[], canAnswerText=False)
        result["messages"] = [m for m in result["messages"] if not (
            m["role"] == "teacher" and (m["id"] in {action, question} or
                (m.get("actionId") == action and raw_prompt and
                 (m["text"].strip() in raw_prompt or raw_prompt in m["text"]))))]
    result["lastAction"] = (
        {
            "kind": last[0],
            "purpose": last[1] or "help",
            "status": last[2],
            "reason": last[3],
        }
        if last
        else None
    )
    if b["status"] in {"ready", "waiting_input", "rejected", "requires_review"} and _unverified_answer(db, e, b):
        result["status"] = "requires_review"
        result["lastAction"] = {"kind": "turn", "purpose": "answer", "status": "review", "reason": None}
    boundary = e["state"].get("changeBoundary")
    if boundary:
        result.update(
            status="pending",
            actionId=None,
            questionId=None,
            prompt="",
            parts=[],
            options=[],
            messages=[
                m
                for m in result["messages"]
                if m["id"] in boundary["messages"] or m["role"] == "learner"
            ],
            delivery=[],
        )
    return result


def read_public(actor, eid):
    from .mastery_guard import history_visible, legacy_restart_plan, visible

    with connect() as db:
        result = public(db, actor, eid)
        if result["status"] == "frozen":
            return result
        _e, bound = binding(db, actor, eid)
    if bound["snapshot"] and not valid_map(
        bound["topic"], bound["snapshot"].get("state") or {}
    ):
        try:
            recoverable = bool(legacy_restart_plan(actor, eid))
        except Exception:
            log.exception("Cannot establish legacy recovery eligibility")
            recoverable = False
        return {
            **result,
            "status": "requires_review",
            "canReconcilePresentation": False,
            "canRestartRejectedAnswer": False,
            "recoverable": recoverable,
            "actionId": None,
            "questionId": None,
            "prompt": "",
            "parts": [],
            "options": [],
            "messages": [],
            "delivery": [],
        }
    if not visible(actor, eid):
        from .mastery_guard import restart_plan

        try:
            recoverable = bool(restart_plan(actor, eid))
        except Exception:
            log.exception("Cannot establish recovery eligibility")
            recoverable = False
        # A draft belongs to the learner. All teacher-derived content, including
        # earlier messages and delivery references, stays in the sealed generation.
        return {
            **result,
            "status": "requires_review",
            "canReconcilePresentation": False,
            "canRestartRejectedAnswer": False,
            "recoverable": recoverable,
            "actionId": None,
            "questionId": None,
            "prompt": "",
            "parts": [],
            "options": [],
            "messages": [],
            "delivery": [],
        }
    with connect() as db:
        _e, current = binding(db, actor, eid)
        if current["generation"] != result["generation"]:
            raise Failure(409, "version_conflict")
        prior = db.execute(
            """SELECT id,public_state,topic,action_version FROM learning_mastery_bindings
            WHERE enrollment=%s AND generation<%s ORDER BY generation""",
            (eid, current["generation"]),
        ).fetchall()
        from .explanation_review import withdrawn

        removed = {ident: withdrawn(db, ident) for ident, _, _, _ in prior}
    history = []
    for ident, public_state, topic, version in prior:
        if history_visible(actor, ident):
            for message in _transcript(public_state):
                projected = _public_message(message, topic.get("teaching_language", "ru"),
                    verified=_display_verified(ident, version, message, public_state.get("displayChecks")))
                if projected["text"] and (message["role"] != "teacher" or message["id"] not in removed[ident]):
                    history.append(projected)
    result["messages"] = [*history, *result["messages"]]
    return result


def _uses_lesson_tools(db, binding):
    row = db.execute(
        "SELECT lesson_tools FROM learning_mastery_guards WHERE binding=%s",
        (binding["id"],),
    ).fetchone()
    return bool(row and row[0])


def _visual_placements(db, actor, eid, binding):
    from . import publication

    if _uses_lesson_tools(db, binding):
        return {}
    state = (binding["snapshot"] or {}).get("state", {})
    active = next(
        (m for m in state.get("map", []) if m["id"] == state.get("active_module_id")),
        None,
    )
    goal = active.get("client_ref") if active else None
    if not goal or not binding["public_state"].get("actionId"):
        return {}
    enrollment = work.one(
        db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,)
    )
    manifest = publication.edition(db, actor, enrollment["edition_id"])["manifest"]
    return {
        _public_id(binding["id"], "visual", key): p
        for key, p in manifest["placements"].items()
        if p["goal"] == goal
        and p["format"] in {"quiz", "graph", "animation"}
        and not p["assists"]
        and p["purpose"] in {"teach", "assess"}
    }


def _current_stimulus(b):
    """Help belongs to the current action but never identifies a new task."""
    from .presentation import safe_teacher_text

    public = b["public_state"]
    action = public.get("actionId")
    if not action:
        return []
    messages = [
        m
        for m in _transcript(public)
        if m["role"] == "teacher"
        and m.get("actionId") == action
        and m["id"] not in public.get("helpMessages", {})
    ]
    return [
        safe_teacher_text(public.get("prompt") or ""),
        *(safe_teacher_text(m["text"]) for m in messages),
    ]


def _lesson_candidates(db, actor, eid, b, variants):
    from . import publication

    # Scoped presentations carry their own identity and delivery evidence.
    # Text similarity cannot identify a task in this protocol.
    if _uses_lesson_tools(db, b):
        return {}
    state = (b["snapshot"] or {}).get("state", {})
    active = next(
        (m for m in state.get("map", []) if m["id"] == state.get("active_module_id")),
        None,
    )
    public = b["public_state"]
    if not active or not public.get("actionId"):
        return {}
    stimulus = _current_stimulus(b)
    normalized = [" ".join(s.casefold().split()) for s in stimulus]
    e = work.one(db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,))
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    result = {}
    for key, p in sorted(manifest["placements"].items()):
        v = variants.get(p["resource"]["objectId"], {})
        text = v.get("text", "")
        if (
            p["goal"] != active.get("client_ref")
            or p["assists"]
            or p["purpose"] not in {"teach", "assess"}
            or v.get("view") not in {"text", "ruler", "graph", "distance-graph"}
            or not text
            or not any(" ".join(text.casefold().split()) in s for s in normalized)
        ):
            continue
        ident = _public_id(b["id"], "lesson-resource", digest(p["resource"]))
        result.setdefault(ident, (p, v))
    return result


def lesson_resources(db, actor, eid, variants):
    """List only resources identified by the currently presented public task."""
    from .mastery_guard import visible

    if not visible(actor, eid):
        return []
    _e, b = binding(db, actor, eid)
    if _e["state"].get("changeBoundary") or _e["stage"] == "paused":
        return []
    candidates = _lesson_candidates(db, actor, eid, b, variants)
    if len(candidates) != 1:
        return []
    result = []
    for ident in candidates:
        try:
            descriptor = resolve_lesson_resource(db, actor, eid, ident, variants)
        except Failure:
            continue
        result.append({k: descriptor[k] for k in ("id", "version", "kind")})
    return result


def resolve_lesson_resource(db, actor, eid, resource_id, variants):
    """Resolve an opaque current-task address and recheck its Library permission."""
    from .executor import gateway
    from .mastery_guard import visible

    if not visible(actor, eid):
        raise Failure(409, "paused")
    _e, b = binding(db, actor, eid)
    work.check(not _e["state"].get("changeBoundary") and _e["stage"] != "paused")
    candidates = _lesson_candidates(db, actor, eid, b, variants)
    if len(candidates) != 1 or resource_id not in candidates:
        raise Failure(409, "version_conflict")
    p, v = candidates[resource_id]
    with gateway(actor) as lib:
        item = lib.read(p)
    if (
        item.get("kind") != "text"
        or item.get("text") != v["text"]
        or item.get("nextOffset") is not None
    ):
        raise Failure(409, "incomplete_mapping")
    kind = "graph" if v["view"] == "distance-graph" else v["view"]
    result = {
        "id": resource_id,
        "version": digest([p["resource"], v["text"], b["id"], b["action_version"]]),
        "kind": kind,
    }
    if kind == "text":
        rows = [
            s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", item["text"]) if s.strip()
        ]
        result["rows"] = [
            {"id": str(uuid5(UUID(resource_id), str(i))), "text": row}
            for i, row in enumerate(rows)
        ]
    else:
        points = v.get("points")
        if not points or len(points["t"]) != len(points["x"]):
            raise Failure(409, "incomplete_mapping")
        result["points"] = [
            {"time": t, "position": x}
            for t, x in zip(points["t"], points["x"], strict=True)
        ]
        result["views"] = (
            ["coordinate", "distance"] if kind == "graph" else ["coordinate"]
        )
    _e, current = binding(db, actor, eid)
    if current["id"] != b["id"] or current["action_version"] != b["action_version"]:
        raise Failure(409, "version_conflict")
    return result


def _lesson_model_grant(db, actor, eid, resource_id, resolve):
    from . import mastery_guard, publication
    from .executor import gateway

    resolve(db, actor, eid, resource_id)
    _e, b = binding(db, actor, eid)
    # The resolver has already checked the current task. Model use requires
    # its own Library permission, including for a publicly displayed task.
    state = (b["snapshot"] or {}).get("state", {})
    active = next(
        (m for m in state.get("map", []) if m["id"] == state.get("active_module_id")),
        None,
    )
    manifest = publication.edition(db, actor, _e["edition_id"])["manifest"]
    placement = next(
        (
            p
            for _, p in sorted(manifest["placements"].items())
            if active
            and p["goal"] == active.get("client_ref")
            and not p["assists"]
            and p["purpose"] in {"teach", "assess"}
            and _public_id(b["id"], "lesson-resource", digest(p["resource"]))
            == resource_id
        ),
        None,
    )
    work.check(placement)
    with gateway(actor) as lib:
        text = mastery_guard._read(lib, placement)
    return {"placement": placement, "sha256": mastery_guard._hash(text)}


def _check_lesson_grant(actor, grant):
    from . import mastery_guard
    from .executor import gateway

    with gateway(actor) as lib:
        text = mastery_guard._read(lib, grant["placement"])
    work.check(mastery_guard._hash(text) == grant["sha256"])


def visuals(actor, eid, variants):
    from .executor import gateway
    from .mastery_guard import visible

    if not visible(actor, eid):
        return []
    with connect() as db:
        _e, b = binding(db, actor, eid)
        if _e["state"].get("changeBoundary") or _e["stage"] == "paused":
            return []
        placements = _visual_placements(db, actor, eid, b)
        version = b["action_version"]
        stimulus = _current_stimulus(b)

    def normalized(text):
        return " ".join(text.casefold().split())

    placements = {
        ident: p
        for ident, p in placements.items()
        if variants.get(p["resource"]["objectId"], {}).get("view")
        in {"distance-graph", "graph"}
        and variants[p["resource"]["objectId"]].get("points")
        and variants[p["resource"]["objectId"]].get("text")
        and any(
            normalized(variants[p["resource"]["objectId"]]["text"]) in normalized(s)
            for s in stimulus
        )
    }
    # A goal may contain several distinct tasks. Never guess which graph is
    # being presented when the current public stimulus does not identify one.
    if len(placements) != 1:
        return []
    result = []
    with gateway(actor) as lib:
        for ident, p in sorted(placements.items()):
            v = variants.get(p["resource"]["objectId"], {})
            if v.get("view") not in {"distance-graph", "graph"} or not v.get("points"):
                continue
            try:
                item = lib.read(p)
            except Failure:
                continue
            if item.get("text") != v.get("text"):
                continue
            xs = v["points"]["x"]
            if v["view"] == "distance-graph":
                distance = [0]
                for previous, current in pairwise(xs):
                    distance.append(distance[-1] + abs(current - previous))
                xs = distance
            points = [
                {"time": t, "position": x}
                for t, x in zip(v["points"]["t"], xs, strict=True)
            ]
            result.append(
                {
                    "id": ident,
                    "kind": "distance-graph"
                    if v["view"] == "distance-graph"
                    else "coordinate-graph",
                    "points": points,
                    "timeUnit": "s",
                    "positionUnit": "m",
                }
            )
            # One stimulus at a time avoids revealing a future task.
            break
    with connect() as db:
        _e, fresh = binding(db, actor, eid)
        work.check(fresh["action_version"] == version and fresh["id"] == b["id"])
    return result


def _receipt(db, actor, key, fingerprint):
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",
        (digest([actor.owner, key]),),
    )
    old = db.execute(
        """SELECT fingerprint,receipt FROM learning_operations
        WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s""",
        (*actor.owner, key),
    ).fetchone()
    if old:
        if old[0] != fingerprint:
            raise Failure(409, "key_conflict")
        return old[1]
    return None


def _store_receipt(db, actor, key, fingerprint, ident, version, state, resource):
    receipt = {
        "key": key,
        "operationId": ident,
        "version": version,
        "state": state,
        "resourceId": resource,
        "revision": None,
        "actions": [],
    }
    db.execute(
        "INSERT INTO learning_operations VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (ident, *actor.owner, key, fingerprint, Jsonb(receipt)),
    )
    return receipt


def _root_turn(db, binding, command, purpose):
    if purpose == "reply":
        row = db.execute(
            """SELECT root_turn FROM learning_mastery_commands WHERE binding=%s
            AND kind='turn' AND status='confirmed' ORDER BY created DESC,id DESC LIMIT 1""",
            (binding,),
        ).fetchone()
        work.check(row and row[0])
        return row[0]
    limit = int(os.getenv("COURSES_MASTERY_TOKEN_LIMIT", "250000"))
    if limit <= 0:
        raise Failure(409, "paused")
    db.execute(
        "INSERT INTO learning_mastery_turns(id,binding,token_limit) VALUES(%s,%s,%s)",
        (command, binding, limit),
    )
    return command


def _finish_receipt(db, operation, state, version):
    # Initial create/start commands have no public operation row.
    db.execute(
        """UPDATE learning_operations SET receipt=receipt || %s WHERE id=%s""",
        (Jsonb({"state": state, "version": version}), operation),
    )


def _outcome(db, job, reason):
    """Append a proven Courses outcome without changing the command fingerprint."""
    db.execute(
        """INSERT INTO learning_mastery_events(binding,event_id,cursor,type,data)
        VALUES(%s,%s,0,'command_outcome',%s) ON CONFLICT(binding,event_id) DO NOTHING""",
        (job["binding"], "course-outcome:" + job["id"], Jsonb({"reason": reason})),
    )


def turn(
    db,
    actor,
    eid,
    version,
    key,
    data,
    *,
    fingerprint=None,
    resolve=None,
    lesson_submission=None,
):
    data = {
        k: v
        for k, v in data.items()
        if (k not in {"lessonSpace", "toolCapabilities", "criterionParts"} or v is not None)
        and (k != "criterionAnswers" or v not in (None, {}))
    }
    fingerprint = fingerprint or digest(["masteryTurn", {"id": eid}, data, version])
    old = _receipt(db, actor, key, fingerprint)
    if old:
        return old
    from . import voice_mastery

    voice_mastery.confirm(db, actor, "mastery", eid, version, data)
    e, b = binding(db, actor, eid, lock=True)
    if b["provider"] == "deeptutor":
        release.require_deeptutor()
    work.check(e["stage"] != "paused" and not e["state"].get("meetingClosed"))
    work.check(not e["state"].get("changeBoundary"))
    work.check(data["generation"] == b["generation"] and version == b["action_version"])
    work.check(b["status"] in {"ready", "waiting_input", "rejected"})
    work.check(not _unverified_answer(db, e, b))
    p = b["public_state"]
    purpose = data["purpose"]
    work.check(purpose == "answer" or not data.get("criterionParts"))
    work.check(purpose == "answer" or not data.get("criterionAnswers"))
    use_draft = data.get("useDraft", False)
    work.check(
        not use_draft
        or (
            purpose == "answer"
            and data.get("baseRevision", 0)
            and not data["text"]
            and not data.get("answers")
            and data.get("source", "text") == "text"
        )
    )
    capabilities = data.get("toolCapabilities")
    if capabilities is not None:
        from . import lesson_presentations

        work.check(
            isinstance(capabilities, list)
            and all(isinstance(c, str) for c in capabilities)
            and len(set(capabilities)) == len(capabilities)
            and set(capabilities) <= lesson_presentations.DEVICE_CAPABILITIES
        )
    work.check(not data.get("lessonSpace") or purpose in {"help", "example_task"})
    if purpose == "answer":
        work.check(
            p.get("questionId")
            and data.get("questionId") == p["questionId"]
            and data.get("actionId") == p.get("actionId")
        )
        from . import lesson_presentations

        work.check(
            lesson_presentations.ready(
                db, actor, eid, version, p["actionId"], capabilities
            )
        )
    elif purpose == "reply":
        work.check(
            (b["snapshot"] or {}).get("state", {}).get("active_action")
            and data.get("questionId") is None
            and not p.get("questionId")
            and p.get("actionId")
            and data.get("actionId") == p["actionId"]
        )
    elif purpose == "diagnostic":
        work.check(
            _can_start_diagnostic(e, b)
            and data.get("questionId") is None
            and data.get("actionId") == p.get("actionId")
            and len(data["text"].strip()) <= 1000
            and not data.get("answers")
            and data.get("source", "text") == "text"
        )
    elif purpose == "example_task":
        work.check(
            data.get("lessonSpace")
            and p.get("actionId")
            and data.get("actionId") == p["actionId"]
            and data.get("questionId") is None
            and not data["text"].strip()
            and not data.get("answers")
            and not use_draft
            and data.get("source", "text") == "text"
        )
    elif purpose in {"message", "text_answer"}:
        work.check(
            not p.get("questionId")
            and data.get("questionId") is None
            and data.get("actionId") == p.get("actionId")
            and not (b["snapshot"] or {}).get("state", {}).get("active_action")
        )
        if purpose == "text_answer":
            prompt = ((b["snapshot"] or {}).get("state") or {}).get("text_prompt") or {}
            work.check(prompt.get("action_id") and data.get("actionId") == p.get("actionId")
                       and data["text"].strip().casefold().strip(" .!?,") not in
                       {"", "да", "нет", "готов", "готова", "готовы", "yes", "no", "ready", "ok", "ок"})
    elif purpose == "help":
        work.check(
            _can_ask_help(db, actor, e, b)
            and p.get("actionId")
            and data.get("actionId") == p["actionId"]
            and data.get("questionId") == p.get("questionId")
            and data["text"].strip()
            and not data.get("answers")
        )
        if e["state"].get("attempt"):
            from . import training_consent

            attempt = work.active(db, e, e["state"]["attempt"])
            work.check(training_consent.allowed(db, actor, b, attempt))
    else:
        raise Failure(422, "invalid_input")
    answers_by_id = data.get("answers") or {}
    part_ids = list(answers_by_id)
    available = {part["id"] for part in p.get("parts", [])}
    work.check(len(set(part_ids)) == len(part_ids) and set(part_ids) <= available)
    if purpose == "message" and answers_by_id:
        raise Failure(422, "invalid_input")
    if (
        not data["text"].strip()
        and not answers_by_id
        and not data.get("criterionAnswers")
        and purpose not in {"diagnostic", "example_task"}
        and not use_draft
    ):
        raise Failure(422, "invalid_input")
    if purpose == "diagnostic":
        from . import lesson_assessment, meeting_review, publication

        manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
        state = ((b["snapshot"] or {}).get("state") or {})
        guidance = meeting_review.guidance(db, actor, eid)
        diagnostic_goals = lesson_assessment.diagnostic_goals(db, actor, manifest, state, capabilities, guidance)
        if not diagnostic_goals:
            ident = uid()
            public_state = dict(p)
            public_state["diagnosticNotice"] = "Нет доступной свежей самостоятельной пробы. Можно продолжить занятие."
            db.execute("UPDATE learning_mastery_bindings SET public_state=%s WHERE id=%s",
                       (Jsonb(public_state), b["id"]))
            return _store_receipt(db, actor, key, fingerprint, ident, version, "confirmed", eid)
        if p.get("diagnosticNotice"):
            p = dict(p)
            p.pop("diagnosticNotice", None)
            db.execute("UPDATE learning_mastery_bindings SET public_state=%s WHERE id=%s", (Jsonb(p), b["id"]))
    ident = uid()
    receipt = _store_receipt(db, actor, key, fingerprint, ident, version, "queued", eid)
    # Provider receives its own opaque IDs, never a client supplied native ID.
    private = b["snapshot"]["state"] if b["snapshot"] else {}
    question = private.get("pending_question") or {}
    if purpose == "answer":
        attempt = work.active(db, e, e["state"]["attempt"])
        expected_point = attempt["context"].get("nativePointId")
        work.check(not expected_point or expected_point == question.get("knowledge_point_id"))
    action = private.get("active_action") or private.get("text_prompt") or {}
    answers = {p["partMap"][part]: answers_by_id[part] for part in part_ids}
    payload = {
        "purpose": purpose,
        "text": data["text"],
        "answers": answers,
        "question_id": question.get("question_id"),
        "action_id": action.get("action_id"),
        "source": data.get("source", "text"),
        "transcriptId": data.get("transcriptId"),
        "publicActionId": p.get("actionId"),
        "publicQuestionId": p.get("questionId"),
        "nativePointId": question.get("knowledge_point_id"),
        "nativePathRevision": private.get("path_revision"),
    }
    if purpose == "diagnostic":
        language = b["topic"].get("teaching_language", "ru")
        payload["text"] = (
            "Предложи самостоятельное задание по одной из доступных целей с разрешённым показом и карточкой для ответа. Учитывай пожелание ученика."
            if language.startswith("ru")
            else "Offer an independent task for one available objective with an authorized presentation and answer card. Consider the learner's preference."
        )
        payload["diagnosticGoals"] = diagnostic_goals
        if data["text"].strip():
            payload["text"] += "\n" + data["text"].strip()
    if purpose == "example_task":
        from . import lesson_presentations

        address = data["lessonSpace"]
        context, grant = lesson_presentations.example_context(
            db, actor, eid, address["id"], address["revision"], capabilities
        )
        payload["lesson_context"] = context
        payload["lesson_grant"] = {"example": grant}
        payload["text"] = (
            "Предложи карточку задания по этому примеру с полем для ответа."
            if b["topic"].get("teaching_language", "ru").startswith("ru")
            else "Offer a task card based on this example with an answer field."
        )
    from . import lesson_meeting

    teacher_scope = lesson_meeting.teacher_scope(db, actor, e)
    if teacher_scope:
        payload["teacherScope"] = teacher_scope
    if capabilities is not None:
        payload["toolCapabilities"] = capabilities
    if purpose in {"message", "diagnostic"} and not e["state"].get("attempt") and not (
        private.get("pending_question") or private.get("active_action")
    ):
        from . import meeting_review

        guidance = meeting_review.guidance(db, actor, eid)
        if guidance and (guidance["openCriteria"] or guidance["confirmedGoals"]):
            payload["assessment_guidance"] = guidance
    if purpose == "help":
        payload["previousStatus"] = b["status"]
        payload["publicActionId"] = p["actionId"]
        if data.get("lessonSpace"):
            from . import lesson_presentations, lesson_space

            address = data["lessonSpace"]
            if _uses_lesson_tools(db, b):
                context, grant = lesson_presentations.shared_context(
                    db, actor, eid, address["id"], address["revision"]
                )
                grant = {"presentation": grant}
            else:
                work.check(resolve)
                context = lesson_space.context(
                    db, actor, eid, address["id"], address["revision"], resolve=resolve
                )
                grant = _lesson_model_grant(
                    db, actor, eid, context["resourceId"], resolve
                )
            payload["lesson_context"] = context
            payload["lesson_grant"] = grant
    if lesson_submission:
        payload["lessonSubmission"] = lesson_submission
    if purpose != "help":
        helped = b["public_state"].get("helpMessages", {})
        if purpose == "answer":
            payload["helpSources"] = {
                m["id"]: helped[m["id"]]["command"] for m in _transcript(b["public_state"])
                if m.get("role") == "teacher" and m.get("actionId") == p.get("actionId")
                and m["id"] in helped and isinstance(helped[m["id"]].get("command"), str)
            }
        observed = {
            r[0]
            for r in db.execute(
                """SELECT fragment_id FROM learning_mastery_delivery
            WHERE binding=%s AND action_id=%s AND kind IN ('shown','played')""",
                (b["id"], p.get("actionId")),
            )
        }
        if helped:
            observed.update(
                r["fragmentId"]
                for r in voice_mastery.receipts(db, actor, "mastery", eid)
                if r["heard"] and r["actionId"] == p.get("actionId")
            )
        payload["help_context"] = [
            v["command"] for k, v in helped.items() if k in observed
        ]
    if purpose == "answer":
        attempt_id = e["state"].get("attempt")
        work.check(attempt_id)
        attempt = work.active(db, e, attempt_id)
        if attempt["mode"] == "training" and attempt["context"].get("previousMode") == "assessment":
            work.check(_structured_answers(db, actor, b, attempt))
        _reconcile_question_delivery(db, actor, eid, b, attempt)
        voice_mastery.reconcile_assistance(db, actor, eid, attempt)
        from . import lesson_presentations

        lesson_presentations.reconcile_marks(db, actor, eid, attempt)
        work.check(data.get("baseRevision") == attempt["work_revision"])
        criterion_answers = data.get("criterionAnswers") or {}
        work.check(not criterion_answers or _structured_answers(db, actor, b, attempt))
        work.check(set(criterion_answers) <= set(attempt["criteria"]))
        work.check(not use_draft or not criterion_answers)
        mapping = data.get("criterionParts") or {}
        work.check(not set(mapping) & set(criterion_answers))
        mapping = {**mapping, **{k: "criterion:" + k for k in criterion_answers}}
        work.check(
            isinstance(mapping, dict)
            and set(mapping) <= set(attempt["criteria"])
            and len(set(mapping.values())) == len(mapping)
            and set(mapping.values()) <= {"answer", *available, *("criterion:" + k for k in criterion_answers)}
        )
        previous = {}
        if attempt["work_revision"]:
            previous = work.one(
                db,
                """SELECT parts FROM learning_work WHERE attempt=%s AND revision=%s""",
                (attempt_id, attempt["work_revision"]),
            )["parts"]
        parts = (
            dict(previous) if use_draft else {
                **answers_by_id, "answer": data["text"],
                **{"criterion:" + k: v for k, v in criterion_answers.items()},
            }
        )
        if use_draft:
            mapping = {**mapping, **{k.removeprefix("criterion:"): k
                       for k in parts if k.startswith("criterion:") and k.removeprefix("criterion:") in attempt["criteria"]}}
        from . import presentation_work

        provenance = presentation_work.read(db, attempt_id, attempt["work_revision"])
        if use_draft and attempt["mode"] == "assessment":
            # A shared interval can be the stop answer even when no text was
            # typed in that field. Keep its origin separate from learner text.
            for transfer in provenance["transfers"]:
                part = transfer["partId"]
                if part == "criterion:stop" and "stop" in attempt["criteria"]:
                    parts.setdefault(part, "")
                    mapping.setdefault("stop", part)
        if not use_draft:
            provenance["transfers"] = []
        provenance["origins"] = {
            k: v
            for k, v in provenance["origins"].items()
            if previous.get(k) == parts.get(k)
        }
        if data.get("source", "text") != "text":
            provenance["origins"].pop("answer", None)
        submitted = presentation_work.submit(
            db, actor, eid, b, attempt, parts, provenance
        )
        if lesson_submission:
            provenance["origins"].update(
                lesson_submission["work"].get("provenance") or {}
            )
        work.check(any(v.strip() for v in submitted.values()))
        _, revision = work.save(
            db,
            attempt,
            {
                "baseRevision": attempt["work_revision"],
                "parts": parts,
                "attachments": [],
                "input": "text",
                "confirmed": True,
                "acceptedEditIds": [],
            },
        )
        presentation_work.store(db, attempt_id, revision, provenance)
        payload["text"] = "\n".join(filter(None, [
            submitted.get("answer", ""),
            *(k.removeprefix("criterion:") + ": " + v for k, v in submitted.items()
              if k.startswith("criterion:") and v.strip()),
        ]))
        payload["answers"] = {
            p["partMap"][k]: v
            for k, v in submitted.items()
            if k != "answer" and k in p["partMap"]
        }
        payload.update(
            attemptId=attempt_id,
            workRevision=revision,
            meetingId=e["state"]["meeting"],
            editionId=e["edition_id"],
            generation=e["generation"],
            criterionParts=mapping,
        )
    root = _root_turn(db, b["id"], ident, purpose)
    db.execute(
        """INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn)
        VALUES(%s,%s,%s,%s,%s)""",
        (ident, b["id"], "help" if purpose == "help" else "turn", Jsonb(payload), root),
    )
    db.execute(
        "UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],)
    )
    work.event(db, e, "mastery-queued", {"operation": ident})
    return receipt


def _reconcile_question_delivery(db, actor, eid, binding, attempt):
    """Interpret prior verified question receipts without modifying their journal."""
    from . import assistance
    from .presentation import safe_teacher_text

    p = binding["public_state"]
    texts = {part["id"]: safe_teacher_text(part.get("prompt", "")) for part in p.get("parts", [])}
    for ident in (p.get("actionId"), p.get("questionId")):
        if ident:
            texts[ident] = safe_teacher_text(p.get("prompt", ""))
    rows = db.execute("""SELECT fragment_id,from_offset,to_offset FROM learning_mastery_delivery
        WHERE binding=%s AND action_id=%s AND kind IN ('shown','played')""",
        (binding["id"], p.get("actionId"))).fetchall()
    for fragment, start, end in rows:
        if fragment in texts:
            assistance.question_delivery(db, actor, eid, attempt, fragment, texts[fragment], start, end,
                                         complete=start is None and end is None)
    _reconcile_prior_method(db, actor, eid, binding, attempt, p)


def _reconcile_prior_method(db, actor, eid, binding, attempt, public):
    from . import assistance

    if (attempt["mode"] != "assessment" or attempt["subject_type"] != "motion.v1"
            or "stop" not in attempt["criteria"]):
        return
    language = binding["topic"].get("teaching_language", "ru")
    original = _transcript(public)
    messages = [_public_message(m, language) for m in original]
    rows = db.execute("""SELECT fragment_id,from_offset,to_offset FROM learning_mastery_delivery
        WHERE binding=%s AND kind IN ('shown','played') AND fragment_id IS NOT NULL""",
        (binding["id"],)).fetchall()
    deliveries = {}
    for fragment, start, end in rows:
        deliveries.setdefault(fragment, []).append((start, end))
    # Older receipts may use offsets from a different public projection.
    # Keep exposure uncertain if the text changed during sanitization.
    for raw, projected in zip(original, messages, strict=True):
        if raw["text"] != projected["text"]:
            deliveries.pop(raw["id"], None)
    assistance.prior_method(db, actor, eid, attempt, messages, public.get("actionId"), deliveries)


def observe(db, actor, eid, version, key, data, *, variants=None):
    fingerprint = digest(["masteryObserve", {"id": eid}, data, version])
    old = _receipt(db, actor, key, fingerprint)
    if old:
        return old
    e, b = binding(db, actor, eid, lock=True)
    work.check(e["stage"] != "paused" and not e["state"].get("meetingClosed"))
    work.check(not e["state"].get("changeBoundary"))
    work.check(data["generation"] == b["generation"] and version == b["action_version"])
    p = b["public_state"]
    work.check(p.get("actionId") and data["actionId"] == p["actionId"])
    fragment = data.get("fragmentId")
    from .presentation import safe_teacher_text

    parts = {part["id"]: safe_teacher_text(part.get("prompt", "")) for part in p.get("parts", [])}
    placements = _visual_placements(db, actor, eid, b) if fragment and variants else {}
    shown_visuals = (
        {v["id"] for v in visuals(actor, eid, variants)} if placements else set()
    )
    visuals_allowed = {
        key: value for key, value in placements.items() if key in shown_visuals
    }
    if fragment:
        work.check(
            fragment
            in {
                p["actionId"],
                p.get("questionId"),
                *parts,
                *p.get("helpMessages", {}),
                *visuals_allowed,
                *(m["id"] for m in p.get("messages", [])),
            }
        )
    start, end = data.get("from"), data.get("to")
    if start is not None or end is not None:
        work.check(start is not None and end is not None and start <= end)
    if fragment in parts and start is not None:
        work.check(0 <= start <= end <= len(parts[fragment]))
    delivery, sequence = data["deliveryId"], data["sequence"]
    prior = db.execute(
        """SELECT fingerprint FROM learning_mastery_delivery
        WHERE binding=%s AND delivery_id=%s AND sequence=%s""",
        (b["id"], delivery, sequence),
    ).fetchone()
    if prior and prior[0] != fingerprint:
        raise Failure(409, "key_conflict")
    if not prior:
        last = db.execute(
            "SELECT max(sequence) FROM learning_mastery_delivery WHERE binding=%s AND delivery_id=%s",
            (b["id"], delivery),
        ).fetchone()[0]
        work.check(sequence == (last + 1 if last is not None else 0))
        db.execute(
            """INSERT INTO learning_mastery_delivery
            (binding,delivery_id,sequence,action_id,channel,kind,fragment_id,from_offset,to_offset,fingerprint)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                b["id"],
                delivery,
                sequence,
                data["actionId"],
                data["channel"],
                data["kind"],
                fragment,
                start,
                end,
                fingerprint,
            ),
        )
        if (e["state"].get("attempt") and data["kind"] in {"shown", "played"}
                and fragment in {p.get("actionId"), p.get("questionId"), *parts} and fragment):
            from . import assistance
            from .presentation import safe_teacher_text

            attempt = work.active(db, e, e["state"]["attempt"])
            text = parts.get(fragment, p.get("prompt", ""))
            assistance.question_delivery(db, actor, eid, attempt, fragment, safe_teacher_text(text),
                                         start, end, complete=start is None and end is None)
        if (
            e["state"].get("attempt")
            and data["kind"] in {"shown", "played"}
            and fragment
            and fragment != p.get("actionId")
            and fragment != p.get("questionId")
            and (
                fragment not in visuals_allowed
                or visuals_allowed[fragment]["purpose"] == "teach"
            )
        ):
            from . import assistance
            from .presentation import safe_teacher_text

            attempt = work.active(db, e, e["state"]["attempt"])
            message = next(
                (
                    m
                    for m in _transcript(p)
                    if m["id"] == fragment and m["role"] == "teacher"
                ),
                None,
            )
            text = safe_teacher_text(message["text"]) if message else None
            assistance.record(
                db,
                actor,
                eid,
                attempt,
                fragment,
                start,
                end,
                text=text,
                complete=data["kind"] == "shown" and start is None and end is None,
            )
            help_message = p.get("helpMessages", {}).get(fragment)
            if help_message and isinstance(help_message.get("command"), str) and isinstance(text, str):
                left, right = ((0, len(text)) if data["kind"] == "shown" and start is None and end is None
                               else (start, end))
                if type(left) is int and type(right) is int and 0 <= left < right <= len(text):
                    work.assistance_source(db, attempt, {
                        "channel": data["channel"], "delivery": delivery, "sequence": sequence,
                        "fragment": fragment, "command": help_message["command"],
                        "from": left, "to": right,
                    })
    return _store_receipt(db, actor, key, fingerprint, uid(), version, "confirmed", eid)


def draft(db, actor, eid, version, key, data):
    fingerprint_data = {k: v for k, v in data.items() if k != "criterionAnswers" or v}
    fingerprint = digest(["masteryDraft", {"id": eid}, fingerprint_data, version])
    old = _receipt(db, actor, key, fingerprint)
    if old:
        return old
    e, b = binding(db, actor, eid, lock=True)
    work.check(e["stage"] != "paused" and not e["state"].get("meetingClosed"))
    work.check(not e["state"].get("changeBoundary"))
    p = b["public_state"]
    work.check(
        data["generation"] == b["generation"]
        and version == b["action_version"]
        and data["actionId"] == p.get("actionId")
        and data["questionId"] == p.get("questionId")
        and e["state"].get("attempt")
    )
    work.check(set(data["answers"]) <= set(p["partMap"]))
    a = work.active(db, e, e["state"]["attempt"])
    if a["mode"] == "training" and a["context"].get("previousMode") == "assessment":
        work.check(_structured_answers(db, actor, b, a))
    criterion_answers = data.get("criterionAnswers") or {}
    work.check(not criterion_answers or _structured_answers(db, actor, b, a))
    work.check(set(criterion_answers) <= set(a["criteria"]))
    from . import presentation_work

    previous = (
        work.one(
            db,
            "SELECT parts FROM learning_work WHERE attempt=%s AND revision=%s",
            (a["id"], a["work_revision"]),
        )["parts"]
        if a["work_revision"]
        else {}
    )
    parts = (
        previous
        if data.get("transfer") or data.get("removeTransfers")
        else {**data["answers"], "answer": data["text"],
              **{"criterion:" + k: v for k, v in criterion_answers.items()}}
    )
    provenance = presentation_work.draft(db, actor, eid, b, a, data, previous, parts)
    _, revision = work.save(
        db,
        a,
        {
            "baseRevision": data["baseRevision"],
            "parts": parts,
            "attachments": [],
            "input": {
                "text": "text",
                "voice_transcript": "dictation",
                "edited_transcript": "edited_transcript",
            }.get(data.get("source", "text"), "text"),
            "confirmed": False,
            "acceptedEditIds": [],
        },
    )
    presentation_work.store(db, a["id"], revision, provenance)
    ident = uid()
    receipt = _store_receipt(
        db, actor, key, fingerprint, ident, version, "confirmed", eid
    )
    db.execute(
        "UPDATE learning_operations SET receipt=%s WHERE id=%s",
        (Jsonb({**receipt, "revision": revision}), ident),
    )
    work.event(db, e, "mastery-draft", {"attempt": a["id"], "revision": revision})
    return {**receipt, "revision": revision}


def recover(db, actor, eid, version, key, data, restart=None):
    fingerprint_data = {k: v for k, v in data.items() if k != "restart" or v}
    fingerprint = digest(["masteryRecover", {"id": eid}, fingerprint_data, version])
    old = _receipt(db, actor, key, fingerprint)
    if old:
        return old
    _e, b = binding(db, actor, eid, lock=True)
    if data.get("restart"):
        from .mastery_guard import visible

        work.check(release.writable() and release.deeptutor_live())
        work.check(visible(actor, eid))
        work.check(_rejected_answer(db, _e, b))
        restart = b["id"]
    if restart:
        work.check(
            b["id"] == restart
            and data["generation"] == b["generation"]
            and version == b["action_version"]
        )
        e = _e
        saved = public(db, actor, eid)["draft"]
        from . import publication

        manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
        if e["state"].get("attempt"):
            db.execute(
                "UPDATE learning_attempts SET closed=true WHERE id=%s",
                (e["state"]["attempt"],),
            )
        db.execute(
            """UPDATE learning_mastery_commands SET status='review',lease=NULL,expires=NULL
                   WHERE binding=%s AND status IN ('queued','sent','unknown')""",
            (b["id"],),
        )
        db.execute(
            "UPDATE learning_mastery_bindings SET status='requires_review' WHERE id=%s",
            (b["id"],),
        )
        generation = db.execute("""SELECT greatest(%s,coalesce(max(generation),0))+1
            FROM learning_mastery_bindings WHERE enrollment=%s""", (e["generation"], eid)).fetchone()[0]
        db.execute("UPDATE learning_enrollments SET generation=%s WHERE id=%s", (generation, eid))
        e["generation"] = generation
        bind(db, actor, e, manifest)
        if saved:
            e["state"]["recoveryDraft"] = saved
            work.event(
                db, e, "mastery-draft-preserved", {"revision": saved["revision"]}
            )
        ident = uid()
        return _store_receipt(db, actor, key, fingerprint, ident, 0, "confirmed", eid)
    unresolved = _unverified_answer(db, _e, b)
    if unresolved:
        work.check(data["generation"] == b["generation"] and version == b["action_version"]
                   and b["status"] in {"ready", "waiting_input", "requires_review"})
        ident = uid()
        receipt = _store_receipt(db, actor, key, fingerprint, ident, version, "queued", eid)
        db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload)
            VALUES(%s,%s,'read',%s)""", (ident, b["id"], Jsonb({"reconcileAnswer": unresolved[0]})))
        db.execute("UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],))
        return receipt
    retry_create = _unstarted_create(db, b)
    work.check(
        data["generation"] == b["generation"]
        and version == b["action_version"]
        and (
            b["status"] in {"ready", "waiting_input", "rejected"}
            or retry_create
            and b["status"] in {"unknown", "requires_review"}
        )
    )
    from . import lesson_presentations

    if not retry_create and lesson_presentations.reconcile_training(db, actor, _e, b):
        return _store_receipt(
            db, actor, key, fingerprint, uid(), version, "confirmed", eid
        )
    ident = uid()
    receipt = _store_receipt(db, actor, key, fingerprint, ident, version, "queued", eid)
    db.execute(
        "INSERT INTO learning_mastery_commands(id,binding,kind,payload) VALUES(%s,%s,%s,'{}')",
        (ident, b["id"], "create" if retry_create else "read"),
    )
    db.execute(
        "UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],)
    )
    return receipt


def _unstarted_create(db, b):
    """A guard is durably installed before any native create can be invoked."""
    if b["snapshot"] or b["action_version"] != 0:
        return False
    if db.execute(
        "SELECT 1 FROM learning_mastery_guards WHERE binding=%s", (b["id"],)
    ).fetchone():
        return False
    rows = db.execute(
        """SELECT kind,status,lease,expires>clock_timestamp() FROM learning_mastery_commands
        WHERE binding=%s ORDER BY created DESC""",
        (b["id"],),
    ).fetchall()
    return bool(
        rows
        and all(
            kind == "create"
            and status in {"unknown", "rejected", "review"}
            and not (lease and live)
            for kind, status, lease, live in rows
        )
    )


def _public_id(binding_id, kind, value):
    return str(uuid5(UUID(binding_id), kind + ":" + value))


def _transcript(public_state):
    if "transcript" in public_state:
        messages = []
        for message in public_state["transcript"]:
            previous = messages[-1] if messages else None
            # Older snapshots appended the action prompt after the teacher's
            # complete turn. Later help can follow that pair in the transcript.
            if (
                previous
                and message["role"] == previous["role"] == "teacher"
                and message["id"] == message.get("actionId")
                and previous.get("actionId") == message.get("actionId")
                and message["text"].strip()
                and _prompt_suffix(previous["text"], message["text"])
            ):
                continue
            messages.append(message)
        return messages
    # Bindings created before transcript persistence retain their teacher text.
    fragments = public_state.get("messages", [])
    result = (
        [
            {
                "id": fragments[0]["id"],
                "text": "".join(m["text"] for m in fragments),
                "role": "teacher",
                "actionId": public_state.get("actionId"),
            }
        ]
        if fragments
        else []
    )
    action = public_state.get("actionId")
    if (
        action
        and public_state.get("prompt")
        and action not in {m["id"] for m in result}
    ):
        result.append(
            {
                "id": action,
                "role": "teacher",
                "text": public_state["prompt"],
                "actionId": action,
            }
        )
    return result


def project(binding_id, result):
    """Allowlist the public fields. Provider cursors, map and attempts stay private."""
    state = result["state"]
    active = state.get("active_action")
    question = None if active else state.get("pending_question")
    text_prompt = None if active or question else state.get("text_prompt")
    source = active or question or text_prompt
    source_id = (active or text_prompt or {}).get("action_id") or (question or {}).get(
        "question_id"
    )
    events = result.get("events", [])
    messages = [
        {
            "id": _public_id(binding_id, "message", ev["event_id"]),
            "text": ev["data"]["text"],
        }
        for ev in events
        if ev["type"] == "content" and isinstance(ev["data"].get("text"), str)
    ]
    message_turns = {
        _public_id(binding_id, "message", ev["event_id"]): ev["data"].get("turn_id")
        or ev["event_id"]
        for ev in events
        if ev["type"] == "content" and isinstance(ev["data"].get("text"), str)
    }
    action = (
        _public_id(binding_id, "action", source_id)
        if source_id
        else (messages[-1]["id"] if messages else None)
    )
    parts = (source or {}).get("questions") or []

    def options(values):
        return [
            v if isinstance(v, str) else v["label"]
            for v in values
            if isinstance(v, str)
            or isinstance(v, dict)
            and isinstance(v.get("label"), str)
        ]

    part_map, public_parts = {}, []
    for p in parts:
        native = p.get("question_id") or p.get("id")
        if not native:
            continue
        public_id = _public_id(binding_id, "part", native)
        part_map[public_id] = native
        public_parts.append(
            {
                "id": public_id,
                "prompt": p.get("prompt", ""),
                "options": options(p.get("options") or []),
                "multiSelect": bool(p.get("multi_select")),
                "allowFreeText": p.get("allow_free_text", True),
            }
        )
    return {
        "actionId": action,
        "questionId": _public_id(binding_id, "question", question["question_id"])
        if question
        else None,
        "prompt": (source or {}).get("prompt", ""),
        "parts": public_parts,
        "partMap": part_map,
        "options": options((source or {}).get("options") or []),
        "messages": messages,
        "messageTurns": message_turns,
        "displayCheckedFragments": [
            _public_id(binding_id, "message", ev["event_id"])
            for ev in events if ev["type"] == "content" and ev["data"].get("display_checked") is True
        ],
    }


def adapter(binding, command, lease):
    from ..engine.deeptutor.mastery import MasteryAdapter
    from .mastery_guard import for_binding

    home = os.getenv("COURSES_MASTERY_HOME")
    if not home:
        raise RuntimeError("mastery_home_required")
    guard = for_binding(binding, command, lease)
    with connect() as db:
        b = work.one(db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding,))
        if b["provider"] == "portable":
            from . import mastery_transfer, publication
            from .portable_mastery import PortableProvider

            e = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],))
            actor = authorize(db, e["app_id"], e["tenant_id"], e["subject_id"], b["account_revision"])
            manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
            links = mastery_transfer.portable_links(db, e, b, manifest)
            return PortableProvider(Path(home), guard=guard, manifest=manifest, links=links)
    return MasteryAdapter(Path(home), guard=guard)


def valid_map(topic, state):
    """Verify explicit native bindings before trusting a generated path."""
    try:
        objectives = topic["objectives"]
        expected = {o["id"] for o in objectives}
        modules = state["map"]
        if (
            not expected
            or len(expected) != len(objectives)
            or len(modules) != len(expected)
        ):
            return False
        if any(len(m.get("knowledge_points", [])) != 1 for m in modules):
            return False
        refs = [m.get("client_ref") for m in modules]
        module_ids = [m.get("id") for m in modules]
        points = {m["client_ref"]: m["knowledge_points"][0] for m in modules}
        point_ids = [p.get("id") for p in points.values()]
        if (
            set(refs) != expected
            or len(points) != len(expected)
            or any(not isinstance(i, str) or not i for i in [*module_ids, *point_ids])
            or len(set(module_ids)) != len(module_ids)
            or len(set(point_ids)) != len(point_ids)
            or any(p.get("client_ref") != key for key, p in points.items())
        ):
            return False
        for objective in objectives:
            point = points[objective["id"]]
            if set(point.get("prerequisite_ids", [])) != {
                points[k]["id"] for k in objective.get("prerequisite_ids", [])
            }:
                return False
            for field in ("source_refs", "required_visual_tasks"):
                if set(point.get(field, [])) != set(objective.get(field, [])):
                    return False
        return True
    except (KeyError, TypeError, AttributeError):
        return False


def claim(db, seconds=600, *, reconcile_only=False):
    reconcile_only = reconcile_only or not release.writable()
    row = db.execute(
        """WITH candidate AS (
          SELECT c.id FROM learning_mastery_commands c
          JOIN learning_mastery_bindings b ON b.id=c.binding
          JOIN learning_enrollments e ON e.id=b.enrollment
          WHERE c.status IN ('queued','sent','unknown') AND NOT e.frozen
          AND (NOT %s OR (c.dispatched AND c.status IN ('sent','unknown')))
          AND (b.provider<>'deeptutor' OR %s
               OR (c.dispatched AND c.status IN ('sent','unknown')))
          AND e.generation=b.generation AND e.executor='deeptutor'
          AND (c.expires IS NULL OR c.expires<=now())
          ORDER BY c.created FOR UPDATE OF c SKIP LOCKED LIMIT 1
        ) UPDATE learning_mastery_commands c SET lease=%s,
          expires=now()+make_interval(secs=>%s),
          status=CASE WHEN c.dispatched THEN 'unknown' ELSE 'sent' END,
          dispatched=true
        FROM candidate WHERE c.id=candidate.id
        RETURNING c.id,c.binding,c.kind,c.payload,c.status,c.dispatched,c.lease""",
        (reconcile_only, release.deeptutor_live(), uid(), seconds),
    ).fetchone()
    if not row:
        return None
    return dict(
        zip(("id", "binding", "kind", "payload", "status", "dispatched", "lease"), row)
    )


def _fence(db, job):
    b = work.one(
        db,
        """SELECT b.* FROM learning_mastery_bindings b
      JOIN learning_enrollments e ON e.id=b.enrollment
      WHERE b.id=%s AND e.generation=b.generation AND e.executor='deeptutor'
      AND NOT e.frozen FOR UPDATE OF b,e""",
        (job["binding"],),
    )
    work.one(
        db,
        """SELECT * FROM learning_mastery_commands WHERE id=%s
      AND lease=%s AND expires>clock_timestamp() FOR UPDATE""",
        (job["id"], job["lease"]),
    )
    e = work.one(
        db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],)
    )
    actor = authorize(
        db, e["app_id"], e["tenant_id"], e["subject_id"], b["account_revision"]
    )
    require(actor, "learn")
    return b


def _legacy_help_action(provider, b, job):
    """Resolve a pre-text-prompt action from the original native content event."""
    from ..engine.deeptutor.mastery import MasteryRejected
    from .presentation import safe_teacher_text

    result = provider.read(b["id"])
    state = result.get("state") or {}
    prompt = state.get("text_prompt") or {}
    public = b["public_state"]
    action = job["payload"].get("publicActionId") or public.get("actionId")
    events = [ev for ev in result.get("events", []) if ev["type"] == "content"]
    last = events[-1] if events else None
    text = "".join(
        ev["data"].get("text", "")
        for ev in events
        if last and ev["data"].get("turn_id") == last["data"].get("turn_id")
    )
    if (
        result.get("status") not in {"ready", "waiting_input"}
        or not valid_map(b["topic"], state)
        or state.get("active_action")
        or state.get("pending_question")
        or not prompt.get("action_id")
        or not last
        or not last["data"].get("turn_id")
        or action != public.get("actionId")
        or _public_id(b["id"], "message", last["event_id"]) != action
        or not prompt.get("prompt")
        or prompt["prompt"] not in safe_teacher_text(text)
    ):
        raise MasteryRejected("legacy_help_action_unverified")
    with connect() as db:
        current = _fence(db, job)
        work.check(current["public_state"].get("actionId") == action)
        snapshot = current["snapshot"]
        snapshot["state"]["text_prompt"] = prompt
        payload = {
            **job["payload"],
            "action_id": prompt["action_id"],
            "publicActionId": action,
        }
        db.execute(
            "UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
            (Jsonb(snapshot), b["id"]),
        )
        db.execute(
            "UPDATE learning_mastery_commands SET payload=%s WHERE id=%s AND lease=%s",
            (Jsonb(payload), job["id"], job["lease"]),
        )
        job["payload"] = payload
    return prompt["action_id"]


def run(job, *, provider=None, reconcile_only=False):
    from ..engine.deeptutor.guard import GuardDenied
    from ..engine.deeptutor.mastery import MasteryRejected

    reconcile_only = reconcile_only or not release.writable()
    with connect() as db:
        b = _fence(db, job)
        if b["provider"] == "deeptutor" and not release.deeptutor_live():
            reconcile_only = True
            if job["status"] == "sent":
                # The claim has not dispatched yet. Leave the original command
                # queued for an explicit re-enable, without invoking the provider.
                db.execute("""UPDATE learning_mastery_commands SET status='queued',
                    dispatched=false,lease=NULL,expires=NULL WHERE id=%s AND lease=%s
                    AND status='sent'""", (job["id"], job["lease"]))
                return False
    reconcile_answer = None
    rejected_answer = False
    pre_dispatch_failure = False
    outcome_reason = None
    try:
        if provider is None:
            try:
                provider = adapter(b["id"], job["id"], job["lease"])
            except (Failure, GuardDenied):
                # Adapter construction has not called the native provider. For
                # create, absence of the durable guard also proves no earlier
                # worker could have entered the native create operation.
                with connect() as db:
                    no_guard = not db.execute(
                        "SELECT 1 FROM learning_mastery_guards WHERE binding=%s",
                        (b["id"],),
                    ).fetchone()
                pre_dispatch_failure = job["kind"] == "create" and no_guard
                raise
        if job["kind"] == "create" and reconcile_only:
            result = provider.read(b["id"])
        elif job["kind"] == "create":
            # Creation is idempotent and does not invoke a model.
            with connect() as db:
                topic = db.execute(
                    "SELECT topic FROM learning_mastery_bindings WHERE id=%s",
                    (b["id"],),
                ).fetchone()[0]
            b["topic"] = topic
            result = provider.create(b["id"], topic)
        elif job["kind"] == "read":
            target = job["payload"].get("reconcileAnswer")
            if target:
                with connect() as db:
                    current = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],))
                    unresolved = _unverified_answer(db, current, b)
                    work.check(unresolved and unresolved[0] == target)
                result = provider.recover(b["id"], command_id=target)
                reconcile_answer = target
                job = {**job, "kind": "turn", "payload": unresolved[1]}
            else:
                result = provider.read(b["id"])
        elif job["kind"] == "help":
            if job["status"] == "unknown" or reconcile_only:
                result = provider.recover_help(b["id"], command_id=job["id"])
            else:
                p = job["payload"]
                if not p.get("action_id") and not p.get("question_id"):
                    p["action_id"] = _legacy_help_action(provider, b, job)
                extra = {}
                if p.get("lesson_context"):
                    with connect() as db:
                        current = work.one(
                            db,
                            "SELECT * FROM learning_enrollments WHERE id=%s",
                            (b["enrollment"],),
                        )
                        actor = authorize(
                            db,
                            current["app_id"],
                            current["tenant_id"],
                            current["subject_id"],
                            b["account_revision"],
                        )
                    if "presentation" in p["lesson_grant"]:
                        from . import lesson_presentations

                        with connect() as db:
                            shared = lesson_presentations.check_shared_context(
                                db,
                                actor,
                                current["id"],
                                p["lesson_grant"]["presentation"],
                            )
                            work.check(shared == p["lesson_context"])
                    else:
                        _check_lesson_grant(actor, p["lesson_grant"])
                    extra["lesson_context"] = p["lesson_context"]
                result = provider.help(
                    b["id"],
                    command_id=job["id"],
                    content=p["text"],
                    action_id=p.get("action_id"),
                    question_id=p.get("question_id"),
                    **extra,
                )
        elif job["status"] == "unknown" or reconcile_only:
            result = provider.recover(b["id"], command_id=job["id"])
        else:
            p = job["payload"]
            kwargs = {"command_id": job["id"], "content": p["text"]}
            if p.get("opening") is True:
                # Only the server-created root turn can use opening projection.
                with connect() as db:
                    root = db.execute(
                        "SELECT root_turn=id FROM learning_mastery_commands WHERE id=%s AND binding=%s",
                        (job["id"], b["id"]),
                    ).fetchone()
                    work.check(root and root[0] and p["purpose"] == "message")
                kwargs["opening"] = True
            if p.get("assessment_guidance"):
                from . import meeting_review

                pre_dispatch_failure = True
                with connect() as db:
                    current = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s",
                                       (b["enrollment"],))
                    actor = authorize(db, current["app_id"], current["tenant_id"],
                                      current["subject_id"], b["account_revision"])
                    work.check(not current["state"].get("attempt")
                               and not current["state"].get("changeBoundary")
                               and meeting_review.guidance(db, actor, current["id"]) == p["assessment_guidance"])
                pre_dispatch_failure = False
            if p["purpose"] == "text_answer" and p.get("text", "").strip():
                prompt = ((b.get("snapshot") or {}).get("state") or {}).get("text_prompt") or {}
                if prompt.get("action_id") and prompt["action_id"] == p.get("action_id"):
                    kwargs["text_answer"] = True
            if p["purpose"] == "diagnostic":
                from . import lesson_assessment, meeting_review, publication

                pre_dispatch_failure = True
                outcome_reason = "diagnostic_scope_unavailable"
                work.check(isinstance(p.get("diagnosticGoals"), list) and p["diagnosticGoals"])
                with connect() as db:
                    current = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s",
                                       (b["enrollment"],))
                    actor = authorize(db, current["app_id"], current["tenant_id"],
                                      current["subject_id"], b["account_revision"])
                    manifest = publication.edition(db, actor, current["edition_id"])["manifest"]
                    state = ((b["snapshot"] or {}).get("state") or {})
                    goals = lesson_assessment.diagnostic_goals(db, actor, manifest, state,
                        p.get("toolCapabilities"), meeting_review.guidance(db, actor, current["id"]))
                    work.check(goals and goals == p.get("diagnosticGoals"))
                pre_dispatch_failure = False
                outcome_reason = None
                kwargs["diagnostic"] = True
                kwargs["diagnostic_goals"] = p.get("diagnosticGoals")
            if p["purpose"] == "example_task":
                from . import lesson_presentations

                pre_dispatch_failure = True
                with connect() as db:
                    current = work.one(
                        db,
                        "SELECT * FROM learning_enrollments WHERE id=%s",
                        (b["enrollment"],),
                    )
                    actor = authorize(
                        db,
                        current["app_id"],
                        current["tenant_id"],
                        current["subject_id"],
                        b["account_revision"],
                    )
                    context = lesson_presentations.check_example_context(
                        db,
                        actor,
                        current["id"],
                        p["lesson_grant"]["example"],
                        p.get("toolCapabilities"),
                    )
                    work.check(context == p["lesson_context"])
                    db.execute(
                        """INSERT INTO learning_mastery_exposures(binding,fragment)
                        VALUES(%s,%s) ON CONFLICT DO NOTHING""",
                        (b["id"], p["lesson_grant"]["example"]["sourceKey"]),
                    )
                pre_dispatch_failure = False
                kwargs.update(example_task=True, lesson_context=context)
            if p["purpose"] == "answer":
                kwargs["mastery_answer"] = {
                    "question_id": p["question_id"],
                    "text": p["text"],
                    "answers": p["answers"],
                }
            elif p["purpose"] == "reply":
                kwargs["user_reply"] = {
                    "action_id": p["action_id"],
                    "text": p["text"],
                    "answers": p["answers"],
                }
            if p.get("help_context"):
                kwargs["help_context"] = p["help_context"]
            if p.get("assessment_guidance"):
                kwargs["assessment_guidance"] = p["assessment_guidance"]
            if b["topic"].get("learner_context"):
                kwargs["learner_context"] = b["topic"]["learner_context"]
            if p.get("teacherScope") and b["provider"] == "deeptutor":
                from . import lesson_meeting, profiles

                with connect() as db:
                    current = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],))
                    actor = authorize(db, current["app_id"], current["tenant_id"],
                                      current["subject_id"], b["account_revision"])
                    work.check(lesson_meeting.teacher_scope(db, actor, current) == p["teacherScope"])
                    settings = profiles.load(db, actor)
                projection = profiles.prepare(actor, p["teacherScope"]["id"], settings,
                    course=current["edition_id"], session=p["teacherScope"]["meeting"], teacher_only=True)
                kwargs["teacher_style"] = projection.teacher
            result = provider.turn(b["id"], **kwargs)
        if (
            job["kind"] != "help"
            and result["status"] in {"ready", "waiting_input"}
            and not valid_map(b["topic"], result["state"])
        ):
            result = {"status": "requires_review"}
        if (job["kind"] == "turn" and job["payload"].get("purpose") == "answer"
                and result["status"] in {"ready", "waiting_input", "requires_review"}):
            if _answer_rejection(job["payload"], result, b):
                rejected_answer = True
            elif (_answer_clarification(job["payload"], result)
                  and valid_map(b["topic"], result.get("state") or {})):
                result = {**result, "status": "waiting_input"}
            elif not (result["status"] in {"ready", "waiting_input"} and
                      _answer_proven(job["payload"], result.get("state") or {}, b,
                                     command_id=reconcile_answer or job["id"]) and
                      not (result.get("state") or {}).get("active_action") and
                      ((result.get("state") or {}).get("pending_question") or {}).get("question_id")
                      != job["payload"].get("question_id")):
                result = {"status": "requires_review"}
        if job["kind"] == "turn" and result["status"] in {"ready", "waiting_input"}:
            from . import lesson_presentations

            try:
                with connect() as db:
                    lesson_presentations.bind_question(
                        db,
                        b["id"],
                        job["id"],
                        result["state"],
                        project(b.get("public_namespace") or b["id"], result)["actionId"],
                        b["action_version"] + 1,
                        validate_only=True,
                    )
            except Failure:
                result = {"status": "requires_review"}
    except MasteryRejected:
        result = {"status": "unknown" if job["status"] == "unknown" else "rejected"}
        if result["status"] == "rejected":
            outcome_reason = "not_started"
    except Failure:
        result = {"status": "rejected" if pre_dispatch_failure else "unknown"}
        if pre_dispatch_failure:
            outcome_reason = outcome_reason or "not_started"
    except GuardDenied:
        result = {"status": "rejected" if pre_dispatch_failure else "requires_review"}
        if pre_dispatch_failure:
            outcome_reason = "not_started"
    except Exception:
        log.exception("Mastery command %s requires reconciliation", job["id"])
        # The provider may have accepted the command before the connection failed.
        result = {"status": "unknown"}
    with connect() as db:
        b = _fence(db, job)
        status = result["status"]
        if rejected_answer:
            db.execute("""INSERT INTO learning_mastery_events(binding,event_id,cursor,type,data)
                VALUES(%s,%s,0,'answer_rejected',%s) ON CONFLICT(binding,event_id) DO NOTHING""",
                (b["id"], "answer-rejected:" + (reconcile_answer or job["id"]),
                 Jsonb({"questionId": job["payload"]["question_id"]})))
        if reconcile_answer and status in {"ready", "waiting_input"}:
            db.execute("UPDATE learning_mastery_commands SET status='confirmed' WHERE id=%s AND binding=%s",
                       (reconcile_answer, b["id"]))
            _finish_receipt(db, reconcile_answer, "confirmed", b["action_version"])
        if (job["kind"] == "turn" and job["payload"].get("purpose") == "answer"
                and status in {"ready", "waiting_input"} and _answer_clarification(job["payload"], result)):
            db.execute("""INSERT INTO learning_mastery_events(binding,event_id,cursor,type,data)
                VALUES(%s,%s,0,'answer_clarified','{}') ON CONFLICT(binding,event_id) DO NOTHING""",
                (b["id"], "answer-clarified:" + (reconcile_answer or job["id"])))
        if (
            job["kind"] == "turn"
            and job["payload"].get("purpose") == "example_task"
            and status in {"ready", "waiting_input"}
        ):
            from . import lesson_presentations

            try:
                e = work.one(
                    db,
                    "SELECT * FROM learning_enrollments WHERE id=%s",
                    (b["enrollment"],),
                )
                actor = authorize(
                    db,
                    e["app_id"],
                    e["tenant_id"],
                    e["subject_id"],
                    b["account_revision"],
                )
                grant = job["payload"]["lesson_grant"]["example"]
                context = lesson_presentations.check_example_context(
                    db, actor, e["id"], grant, job["payload"].get("toolCapabilities")
                )
                work.check(context == job["payload"]["lesson_context"])
            except Failure:
                status = "requires_review"
        transition = None
        if job["kind"] == "turn" and status in {"ready", "waiting_input"}:
            from . import lesson_presentations

            try:
                transition = lesson_presentations.transition_for_question(
                    db, b["id"], job["id"], result["state"]
                )
            except Failure:
                status = "requires_review"
        if (
            job["kind"] == "turn"
            and status == "failed"
            and result.get("unchanged") is True
        ):
            # A terminal native failure is retryable only when the provider
            # verified that the learning action and evidence did not change.
            before = (b["snapshot"] or {}).get("state")
            after = result.get("state")
            fields = (
                "path_revision",
                "map",
                "pending_question",
                "active_action",
                "attempts",
                "active_module_id",
                "active_point_id",
            )
            if before and after and all(before.get(k) == after.get(k) for k in fields):
                _outcome(db, job, "native_failed_unchanged")
                previous = (b["snapshot"] or {}).get("status")
                restored = (
                    previous
                    if previous in {"ready", "waiting_input"}
                    else "waiting_input"
                )
                db.execute(
                    "UPDATE learning_mastery_bindings SET status=%s WHERE id=%s",
                    (restored, b["id"]),
                )
                db.execute(
                    """UPDATE learning_mastery_commands SET status='rejected',lease=NULL,expires=NULL
                              WHERE id=%s""",
                    (job["id"],),
                )
                _finish_receipt(db, job["id"], "rejected", b["action_version"])
                return True
            status = "requires_review"
        elif status == "failed":
            status = "requires_review"
        if job["kind"] == "help" and status == "ready":
            from .presentation import safe_teacher_text

            p = job["payload"]
            public = b["public_state"]
            transcript = _transcript(public)
            transcript.append(
                {
                    "id": _public_id(b["id"], "help-learner", job["id"]),
                    "role": "learner",
                    "text": p["text"],
                    "actionId": public.get("actionId"),
                }
            )
            helps = dict(public.get("helpMessages", {}))
            text = "".join(
                ev["data"].get("text", "")
                for ev in result.get("events", [])
                if ev["type"] == "content"
            )
            text = safe_teacher_text(text)
            if text:
                mid = _public_id(b["id"], "help-teacher", job["id"])
                helps[mid] = {"text": text, "command": job["id"]}
                transcript.append(
                    {
                        "id": mid,
                        "role": "teacher",
                        "text": text,
                        "actionId": public.get("actionId"),
                    }
                )
            public.update(transcript=transcript, helpMessages=helps)
            restored = p.get("previousStatus", "waiting_input")
            db.execute(
                "UPDATE learning_mastery_bindings SET public_state=%s,status=%s WHERE id=%s",
                (Jsonb(public), restored, b["id"]),
            )
            db.execute(
                """UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,expires=NULL
                          WHERE id=%s""",
                (job["id"],),
            )
            _finish_receipt(db, job["id"], "confirmed", b["action_version"])
            return True
        if job["kind"] == "help" and status == "rejected":
            # Help runs in a separate conversation. A proven pre-start refusal
            # cannot invalidate the suspended study action or its draft.
            previous = job["payload"].get("previousStatus", "waiting_input")
            db.execute(
                "UPDATE learning_mastery_bindings SET status=%s WHERE id=%s",
                (previous, b["id"]),
            )
            db.execute(
                """UPDATE learning_mastery_commands SET status='rejected',lease=NULL,expires=NULL
                          WHERE id=%s""",
                (job["id"],),
            )
            _finish_receipt(db, job["id"], "rejected", b["action_version"])
            return True
        if status in {"ready", "waiting_input"}:
            for ev in result.get("events", []):
                db.execute(
                    """INSERT INTO learning_mastery_events(binding,event_id,cursor,type,data)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(binding,event_id) DO NOTHING""",
                    (
                        b["id"],
                        ev["event_id"],
                        ev["cursor"],
                        ev["type"],
                        Jsonb(ev["data"]),
                    ),
                )
            public_state = project(b.get("public_namespace") or b["id"], result)
            old_public = b["public_state"]
            if (job["kind"] == "read" and not result.get("events")
                and all(public_state.get(k) == old_public.get(k)
                        for k in ("actionId", "questionId", "prompt", "parts", "partMap", "options"))):
                # A read without events does not erase the previously delivered
                # message projection or create a new learning action.
                public_state["messages"] = old_public.get("messages", [])
                public_state["messageTurns"] = old_public.get("messageTurns", {})
            old_projection = {
                k: v
                for k, v in old_public.items()
                if k
                not in {
                    "transcript",
                    "heldQuestionId",
                    "transcriptTurns",
                    "helpMessages",
                    "displayChecks",
                }
            }
            comparable_state = {k: v for k, v in public_state.items() if k != "displayCheckedFragments"}
            increment = int(job["kind"] != "read" or comparable_state != old_projection)
            if job["kind"] == "read":
                from . import mastery_transfer

                mastery_transfer.read_boundary(
                    db, b, public_state, result["state"], b["action_version"] + increment
                )
            if job["kind"] == "turn":
                from . import lesson_presentations

                lesson_presentations.bind_question(
                    db,
                    b["id"],
                    job["id"],
                    result["state"],
                    public_state["actionId"],
                    b["action_version"] + increment,
                )
            transcript = _transcript(old_public)
            checked_messages = {
                m["id"] for m in transcript
                if m["role"] == "teacher"
                and _display_verified(b["id"], b["action_version"], m, old_public.get("displayChecks"))
            }
            checked_fragments = set(public_state.pop("displayCheckedFragments", []))
            if (
                job["kind"] == "turn"
                and db.execute(
                    "SELECT 1 FROM learning_operations WHERE id=%s", (job["id"],)
                ).fetchone()
            ):
                p = job["payload"]
                text = "\n".join(v for v in [p["text"], *p["answers"].values()] if v)
                transcript.append(
                    {
                        "id": _public_id(b["id"], "learner", job["id"]),
                        "role": "learner",
                        "text": text,
                        "actionId": old_public.get("actionId"),
                    }
                )
            turns = _merge_teacher_fragments(
                transcript, old_public, public_state, checked_messages, checked_fragments
            )
            public_state["displayChecks"] = {
                m["id"]: {"version": b["action_version"] + increment,
                          "digest": _display_signature(b["id"], b["action_version"] + increment, m)}
                for m in transcript if m["id"] in checked_messages and m["role"] == "teacher"
            }
            public_state["transcriptTurns"] = turns
            public_state["helpMessages"] = old_public.get("helpMessages", {})
            already_shown = (
                transcript
                and transcript[-1]["role"] == "teacher"
                and transcript[-1].get("actionId") == public_state["actionId"]
                and _has_prompt_line(transcript[-1]["text"], public_state["prompt"])
            )
            if (
                public_state["prompt"]
                and public_state["actionId"]
                and not already_shown
                and public_state["actionId"] not in {m["id"] for m in transcript}
            ):
                transcript.append(
                    {
                        "id": public_state["actionId"],
                        "role": "teacher",
                        "text": public_state["prompt"],
                        "actionId": public_state["actionId"],
                    }
                )
            public_state["transcript"] = transcript
            state = result["state"]
            pending = state.get("pending_question")
            old_held = old_public.get("heldQuestionId") or old_public.get("questionId")
            held = (
                old_held
                if state.get("active_action") and old_held
                else _public_id(b.get("public_namespace") or b["id"], "question", pending["question_id"])
                if pending
                else None
            )
            public_state["heldQuestionId"] = held
            e = work.one(
                db,
                "SELECT * FROM learning_enrollments WHERE id=%s FOR UPDATE",
                (b["enrollment"],),
            )
            old_attempt = e["state"].get("attempt")
            if held != old_held:
                if old_attempt:
                    accepted = db.execute(
                        """SELECT id,payload FROM learning_mastery_commands
                        WHERE binding=%s AND payload->>'attemptId'=%s
                        AND (status='confirmed' OR id=%s OR id=%s)
                        ORDER BY created DESC LIMIT 1""",
                        (b["id"], old_attempt, job["id"], reconcile_answer or job["id"]),
                    ).fetchone()
                    submitted = accepted[1] if accepted else {}
                    native_question = submitted.get("question_id")
                    native_attempts = [item for item in state.get("attempts", [])
                                       if item.get("question_id") == native_question
                                       and not item.get("voided")]
                    proven = (native_question and len(native_attempts) == 1
                              and _answer_proven(submitted, state, b, require_pending=False,
                                                 command_id=accepted[0]))
                    if (
                        proven
                        and submitted.get("attemptId") == old_attempt
                        and submitted.get("workRevision")
                    ):
                        attempt = work.active(db, e, old_attempt)
                        submission = uid()
                        native_attempt = native_attempts[0]
                        native_verdict = None
                        if (attempt["mode"] == "assessment"
                                and (type(native_attempt.get("correct")) is bool
                                     or native_attempt.get("result") == "partial")
                                and isinstance(native_attempt.get("knowledge_point_id"), str)
                                and native_attempt["knowledge_point_id"]):
                            native_verdict = {
                                "binding": b["id"], "generation": submitted.get("generation"),
                                "attemptId": old_attempt, "workRevision": submitted["workRevision"],
                                "submissionId": submission, "questionId": native_question,
                                "pointId": native_attempt["knowledge_point_id"],
                                "correct": native_attempt.get("correct"),
                                "result": native_attempt.get("result"),
                            }
                        db.execute(
                            """INSERT INTO learning_submissions
                            (id,attempt,work_revision,operation,conditions)
                            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(attempt) DO NOTHING""",
                            (
                                submission,
                                old_attempt,
                                submitted["workRevision"],
                                accepted[0],
                                Jsonb(
                                    {
                                        "binding": b["id"],
                                        "meetingId": submitted.get("meetingId"),
                                        "generation": submitted.get("generation"),
                                        "editionId": submitted.get("editionId"),
                                        "accountRevision": b["account_revision"],
                                        "actionId": submitted.get("publicActionId") or submitted.get("actionId"),
                                        "questionId": submitted.get("question_id"),
                                        "nativeVerdict": native_verdict,
                                        "publicQuestionId": submitted.get("publicQuestionId"),
                                        "criterionParts": submitted.get("criterionParts", {}),
                                        "goal": attempt["context"].get("goal"),
                                        "uncertainAssistance": attempt["context"].get("uncertainAssistance", []),
                                        "assistanceSources": attempt["context"].get("assistanceSources", []),
                                        "helpSources": submitted.get("helpSources", {}),
                                        "teacher": e["teacher"],
                                        "mode": attempt["mode"],
                                        "family": attempt["family"],
                                        "assistance": attempt["assistance"],
                                    }
                                ),
                            ),
                        )
                        from . import meeting_review

                        saved_submission = work.one(
                            db, "SELECT id FROM learning_submissions WHERE attempt=%s", (old_attempt,)
                        )["id"]
                        meeting_review.reconcile(
                            db, b["id"], submitted.get("publicActionId") or submitted.get("actionId")
                        )
                        meeting_review.enqueue(db, saved_submission)
                        from . import intents

                        intents.answer_boundary(
                            db, e, b["id"], {m["id"] for m in _transcript(old_public)}
                        )
                    db.execute(
                        "UPDATE learning_attempts SET closed=true WHERE id=%s",
                        (old_attempt,),
                    )
                    e["state"].pop("attempt", None)
                if (
                    held
                    and e["stage"] != "paused"
                    and not e["state"].get("changeBoundary")
                ):
                    from . import publication

                    actor = authorize(
                        db,
                        e["app_id"],
                        e["tenant_id"],
                        e["subject_id"],
                        b["account_revision"],
                    )
                    manifest = publication.edition(db, actor, e["edition_id"])[
                        "manifest"
                    ]
                    from . import assistance

                    criteria = assistance.criteria_for(manifest, state)
                    review_sid = None
                    if transition:
                        review_sid = transition.get("reviewStep")
                        criteria = {
                            key: manifest["criteria"][key]["criterion"]["revision"]
                            for key in transition["criteria"]
                        }
                    review_step = manifest["steps"].get(review_sid) if review_sid else None
                    review_context = {}
                    if review_step:
                        from .tool_sources import ASSESSMENT_FAMILIES

                        review_context = {
                            "reviewStep": review_sid,
                            "eligibleCriteria": sorted(criteria),
                            "method": review_step["method"],
                            "view": review_step["view"],
                            "recommended": review_step["placements"],
                        }
                        from .lesson_assessment import native_point

                        point = native_point(state, transition["goal"])
                        if point:
                            review_context["nativePointId"] = point
                        if review_step["type"] == "motion.v1":
                            from . import motion

                            variant = review_step["variant"]
                            review_context["answerForm"] = {
                                "revision": 1,
                                "edition": manifest["edition"],
                                "units": motion.form_units(manifest["edition"], variant["id"],
                                                           variant["revision"]),
                            }
                    e["state"]["attempt"] = work.begin(
                        db,
                        e,
                        step=review_sid or "mastery",
                        variant=review_step["variant"]["id"] if review_step else "mastery",
                        revision=review_step["variant"]["revision"] if review_step else 1,
                        family=ASSESSMENT_FAMILIES.get(
                            review_step["variant"]["id"], b["id"]
                        ) if review_step else b["id"],
                        mode="assessment" if transition else "training",
                        subject=manifest["steps"][manifest["entry"]]["type"],
                        evaluation_ref=transition["evaluationRef"]
                        if transition
                        else held,
                        criteria=criteria,
                        context={
                            "binding": b["id"],
                            "question": held,
                            "goal": transition["goal"] if transition else assistance.goal_for(manifest, state),
                            **review_context,
                        },
                    )
                    if transition:
                        attempt = work.active(db, e, e["state"]["attempt"])
                        _reconcile_prior_method(db, actor, e["id"], b, attempt, public_state)
                    if transition:
                        lesson_presentations.attach_attempt(
                            db, transition, e["state"]["attempt"]
                        )
                    else:
                        lesson_presentations.attach_training_attempt(
                            db,
                            b["id"],
                            pending["question_id"] if pending else None,
                            e["state"]["attempt"],
                        )
                work.event(
                    db, e, "mastery-action", {"actionId": public_state["actionId"]}
                )
            if (
                not e["state"].get("attempt")
                and e["stage"] != "paused"
                and not e["state"].get("changeBoundary")
            ):
                from . import lesson_meeting

                lesson_meeting.ensure_attempt(
                    db,
                    actor=authorize(
                        db,
                        e["app_id"],
                        e["tenant_id"],
                        e["subject_id"],
                        b["account_revision"],
                    ),
                    e=e,
                    b={**b, "public_state": public_state, "status": status},
                )
                if e["state"].get("attempt"):
                    work.event(
                        db,
                        e,
                        "mastery-attempt-restored",
                        {"actionId": public_state["actionId"]},
                    )
            db.execute(
                """UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,
                action_version=action_version+%s,status=%s WHERE id=%s""",
                (Jsonb(result), Jsonb(public_state), increment, status, b["id"]),
            )
            db.execute(
                "UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,expires=NULL WHERE id=%s",
                (job["id"],),
            )
            _finish_receipt(db, job["id"], "confirmed", b["action_version"] + increment)
            candidate = db.execute(
                """SELECT 1 FROM learning_intent_selections
                WHERE enrollment=%s AND status IN ('preparing','unknown')
                UNION ALL SELECT 1 FROM learning_outcome_changes WHERE candidate_enrollment=%s
                AND status IN ('pending','unknown')""",
                (b["enrollment"], b["enrollment"]),
            ).fetchone()
            if (job["kind"] == "create" and not candidate and not reconcile_only
                    and (b["provider"] != "deeptutor" or release.deeptutor_live())):
                # Starting is a normal teacher turn, never a locally selected step.
                command = uid()
                root = _root_turn(db, b["id"], command, "message")
                db.execute(
                    """INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn)
                    VALUES(%s,%s,'turn',%s,%s)""",
                    (
                        command,
                        b["id"],
                        Jsonb({"purpose": "message", "text": "Начни занятие.", "opening": True}),
                        root,
                    ),
                )
                db.execute(
                    "UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s",
                    (b["id"],),
                )
        else:
            if outcome_reason:
                _outcome(db, job, outcome_reason)
            internal = {
                "unknown": "unknown",
                "pending": "unknown",
                "rejected": "rejected",
                "requires_review": "review",
            }.get(status, "review")
            public_status = {"review": "requires_review"}.get(internal, internal)
            db.execute(
                "UPDATE learning_mastery_bindings SET status=%s WHERE id=%s",
                (public_status, b["id"]),
            )
            db.execute(
                """UPDATE learning_mastery_commands SET status=%s,lease=NULL,
                expires=CASE WHEN %s='unknown' THEN now()+interval '10 seconds' END WHERE id=%s""",
                (internal, internal, job["id"]),
            )
            _finish_receipt(db, job["id"], public_status, b["action_version"])
    return True


def tick(*, provider=None):
    reconcile_only = not release.writable()
    with connect() as db:
        job = claim(db, reconcile_only=reconcile_only)
    if not job:
        return False
    try:
        return run(job, provider=provider, reconcile_only=reconcile_only)
    except Failure:
        # Revoked ownership or an expired lease cannot authorize a second dispatch.
        with connect() as db:
            db.execute(
                """UPDATE learning_mastery_commands SET status='review',lease=NULL,expires=NULL
                WHERE id=%s AND lease=%s""",
                (job["id"], job["lease"]),
            )
        return False
