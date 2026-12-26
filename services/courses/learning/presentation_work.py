"""Immutable provenance for explicit transfers into a Mastery work draft."""

from psycopg.types.json import Jsonb

from ..storage import uid
from . import lesson_presentations, voice_mastery, work


def _part_allowed(part, b, attempt):
    return (part == "answer" or part in b["public_state"].get("partMap", {})
            or (attempt["mode"] == "assessment" and isinstance(part, str)
                and part.startswith("criterion:")
                and part.removeprefix("criterion:") in attempt["criteria"]))


def _label(context):
    selection = context["selection"]
    if "event" in context:
        return "Событие: " + context["event"]["label"]
    if "interval" in selection:
        start, end = selection["interval"]
        return f"Интервал {start:g}–{end:g} с"
    return f"Момент {selection['time']:g} с"


def read(db, attempt, revision):
    row = db.execute(
        "SELECT provenance FROM learning_presentation_work WHERE attempt=%s AND revision=%s",
        (attempt, revision),
    ).fetchone()
    return row[0] if row else {"transfers": [], "origins": {}}


def store(db, attempt, revision, provenance):
    if provenance["transfers"] or provenance["origins"]:
        db.execute(
            "INSERT INTO learning_presentation_work VALUES(%s,%s,%s)",
            (attempt, revision, Jsonb(provenance)),
        )


def draft(db, actor, eid, b, attempt, data, previous, parts):
    prior = read(db, attempt["id"], attempt["work_revision"])
    transfers = list(prior["transfers"])
    origins = {
        k: v for k, v in prior["origins"].items() if previous.get(k) == parts.get(k)
    }
    remove = data.get("removeTransfers") or []
    work.check(
        isinstance(remove, list)
        and len(set(remove)) == len(remove)
        and set(remove) <= {t["id"] for t in transfers}
    )
    transfers = [t for t in transfers if t["id"] not in remove]
    transfer = data.get("transfer")
    if transfer:
        work.check(
            not data.get("text")
            and not data.get("answers")
            and not data.get("criterionAnswers")
            and data.get("source", "text") == "text"
        )
        part = transfer["partId"]
        work.check(_part_allowed(part, attempt=attempt, b=b))
        row, instance = lesson_presentations._current(
            db, actor, eid, transfer["presentationId"], b["action_version"]
        )
        question = ((b["snapshot"] or {}).get("state") or {}).get(
            "pending_question"
        ) or {}
        work.check(
            row["question_id"]
            and row["question_id"] == question.get("question_id")
            and instance["version"] == transfer["presentationVersion"]
        )
        context, _grant = lesson_presentations.shared_context(
            db, actor, eid, transfer["presentationId"], transfer["revision"]
        )
        work.check(
            len(transfers) < 100
            and not any(
                t["partId"] == part
                and t["presentationId"] == transfer["presentationId"]
                and t["revision"] == transfer["revision"]
                for t in transfers
            )
        )
        transfers.append(
            {**transfer, "id": uid(), "label": _label(context), "context": context}
        )
    source, transcript = data.get("source", "text"), data.get("transcriptId")
    if source != "text":
        part = data.get("sourcePartId") or "answer"
        work.check(
            not transfer
            and transcript
            and part in parts
            and parts[part].strip()
            and _part_allowed(part, b, attempt)
        )
        p = b["public_state"]
        origin = {"source": source, "transcriptId": transcript}
        voice_mastery.validate_work_draft(
            db,
            actor,
            eid,
            b["action_version"],
            {
                **origin,
                "generation": b["generation"],
                "purpose": "answer",
                "actionId": p.get("actionId"),
                "questionId": p.get("questionId"),
                "text": parts[part],
            },
        )
        origins[part] = origin
    else:
        work.check(not transcript and not data.get("sourcePartId"))
    return {"transfers": transfers, "origins": origins}


def public(provenance):
    return {
        "transfers": [
            {k: v for k, v in t.items() if k != "context"}
            for t in provenance["transfers"]
        ],
        "origins": provenance["origins"],
    }


def submit(db, actor, eid, b, attempt, parts, provenance):
    """Reauthorize pinned selections and consume dictated origins on explicit submit."""
    for transfer in provenance["transfers"]:
        row, instance = lesson_presentations._current(
            db, actor, eid, transfer["presentationId"], b["action_version"]
        )
        work.check(
            row["question_id"]
            and instance["version"] == transfer["presentationVersion"]
            and _part_allowed(transfer["partId"], b, attempt)
        )
    p = b["public_state"]
    for part, origin in provenance["origins"].items():
        work.check(part in parts)
        voice_mastery.validate_work_draft(
            db,
            actor,
            eid,
            b["action_version"],
            {
                **origin,
                "generation": b["generation"],
                "purpose": "answer",
                "actionId": p.get("actionId"),
                "questionId": p.get("questionId"),
                "text": parts[part],
            },
            consume=True,
            retained=True,
                work_ref=(attempt["id"], attempt["work_revision"], part),
        )
    result = dict(parts)
    for transfer in provenance["transfers"]:
        part = transfer["partId"]
        result[part] = "\n".join(
            filter(None, [result.get(part), "Выбранный участок. " + transfer["label"]])
        )
    return result
