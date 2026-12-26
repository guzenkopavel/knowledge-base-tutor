"""Load a least-privilege snapshot and return a draft, never a learner answer."""

import json

import psycopg
from psycopg.rows import dict_row

from .. import assets, budget, catalog, fragments
from ..auth import Failure
from . import POLICY, AuthoringError, Input, parse

TYPES = {
    "text/markdown": ".md",
    "text/plain": ".txt",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def _input(db, actor, ref):
    doc, _, _ = catalog.authorized(db, actor, ref, "model")
    selection = fragments.select(doc, ref, "model")
    asset = doc.get("asset", {})
    if asset.get("kind") == "file":
        ext = TYPES.get(asset["mediaType"].partition(";")[0])
        if not ext or selection:
            raise AuthoringError("unsupported_source")
        return Input(ref, assets.load(asset), extension=ext)
    if doc["kind"] == "knowledge":
        knowledge = doc["knowledge"]
        text = "\n".join(knowledge[k] for k in ("statement", "conditions", "limits"))
    elif asset.get("kind") == "inline":
        text = asset["text"]
    else:
        raise AuthoringError("unsupported_source")
    if selection:
        loc = selection["locator"]
        if loc["unit"] == "char":
            text = text[loc["start"] : loc["end"]]
        elif (
            loc["unit"] == "ms"
            and doc["format"] == "video"
            and asset["representation"] == "transcript"
        ):
            # A transcript needs timed cues to isolate a selected interval.
            try:
                cues = json.loads(text)
                inside = [
                    {
                        "start": c["startMs"] / 1000,
                        "end": c["endMs"] / 1000,
                        "text": c["text"],
                    }
                    for c in cues
                    if loc["start"] <= c["startMs"] < c["endMs"] <= loc["end"]
                ]
            except (ValueError, KeyError, TypeError):
                raise AuthoringError("invalid_transcript") from None
            record = {
                "startMs": loc["start"],
                "endMs": loc["end"],
                "material": {"transcript": {"cues": inside}},
            }
            return Input(ref, json.dumps(record).encode(), kind="mark")
        else:
            raise AuthoringError("unsupported_fragment")
    if doc.get("format") in {"animation", "quiz"}:
        if doc["format"] == "quiz":
            payload = {"questions": [{"question": text}]}
        else:
            payload = {"description": text}
        block = {
            "id": ref.get("fragmentId", ref["objectId"]),
            "type": doc["format"],
            "status": "ready",
            "payload": payload,
        }
        return Input(ref, json.dumps([block]).encode(), kind="book")
    return Input(ref, text.encode())


def prepare(dsn, key, request, *, controlled_text=None):
    if request["policy"] != POLICY:
        raise AuthoringError("policy_mismatch")
    with psycopg.connect(dsn) as db:
        with db.cursor(row_factory=dict_row) as cursor:
            work = cursor.execute(
                """SELECT * FROM library_work WHERE provider_key=%s
                 AND state='running' AND available_at>clock_timestamp() AND dispatch_started
                 AND provider_receipt IS NULL FOR UPDATE""",
                (key,),
            ).fetchone()
        if not work or work["request"] != request or not budget.current(db, work):
            raise AuthoringError("request_not_authorized")
        actor = budget.requester(db, work)
        inputs = [_input(db, actor, ref) for ref in request["inputs"]]
    proposals = parse(inputs)
    if not proposals:
        raise AuthoringError("empty_selection")
    if request["task"] == "extract":
        matches = [r for r in proposals if r["format"] == request["format"]]
        if not matches:
            raise AuthoringError("unsupported_format")
        first = matches[0]
        proposal = {**first, "text": "\n\n".join(m["text"] for m in matches)}
    else:
        if not controlled_text:
            raise AuthoringError("controlled_output_required")
        proposal = {
            "text": controlled_text,
            "origin": proposals[0]["origin"] + ":controlled",
        }
    proposal["sources"] = [
        {k: p[k] for k in ("ref", "origin", "locator", "fragmentId")} for p in proposals
    ]
    return proposal


def candidate(dsn, key, request, text):
    try:
        return prepare(dsn, key, request, controlled_text=text)
    except (AuthoringError, Failure):
        # No call to an alternate provider on rejection or missing isolation.
        return {"error": "authoring_unavailable"}
