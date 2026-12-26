"""Bounds are source-relative. Never convert a media locator to a text offset."""

from .access import missing
from .auth import Failure


def validate(doc):
    ids = set()
    for part in doc.get("fragments", []):
        loc = part["locator"]
        unit = loc["unit"]
        if part["fragmentId"] in ids:
            raise Failure(422, "invalid_request")
        ids.add(part["fragmentId"])
        if unit == "block":
            continue
        start, end = loc["start"], loc["end"]
        if end < start or (unit != "page" and end == start):
            raise Failure(422, "invalid_request")
        if unit == "ms" and doc["format"] not in {"audio", "animation", "video"}:
            raise Failure(422, "invalid_request")
        if (
            unit == "char"
            and doc["asset"]["kind"] == "inline"
            and end > len(doc["asset"]["text"])
        ):
            raise Failure(422, "invalid_request")


def visible(part, purpose):
    classification = part["classification"]
    if classification == "key":
        return False
    if classification in {"solution", "explanation", "hint"}:
        return purpose == "review"
    return True


def select(doc, ref, purpose):
    parts = doc.get("fragments", [])
    selected = None
    if "fragmentId" in ref:
        selected = next(
            (p for p in parts if p["fragmentId"] == ref["fragmentId"]), None
        )
        if not selected or not visible(selected, purpose):
            missing()
    for other in parts:
        if visible(other, purpose):
            continue
        if (
            not selected
            or selected["locator"]["unit"] != "char"
            or other["locator"]["unit"] != "char"
            or doc["asset"]["kind"] != "inline"
        ):
            missing()
        a, b = selected["locator"], other["locator"]
        if a["start"] < b["end"] and b["start"] < a["end"]:
            missing()
    return selected
