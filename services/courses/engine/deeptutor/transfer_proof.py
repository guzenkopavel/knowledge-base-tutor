"""Authenticate minimal portable submission receipts across provider boundaries."""
import hashlib
import hmac
import json
from copy import deepcopy

from ...http.auth import server


def signature(scope, capsule_ref, receipt):
    key = hashlib.sha256(b"courses/mastery-transfer-receipt/v1\0" + server(scope[0]).encode()).digest()
    payload = json.dumps([scope, capsule_ref, receipt], sort_keys=True,
                         ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def verify(scope, capsule_ref, signed):
    if not isinstance(signed, dict) or set(signed) != {"receipt", "signature"}:
        return False
    return isinstance(signed["signature"], str) and hmac.compare_digest(
        signed["signature"], signature(scope, capsule_ref, signed["receipt"]))


def submitted(state, signed):
    """Apply a verified submission without asserting a grade or creating a review."""
    receipt = signed["receipt"]
    pending = state.get("pending_question") or {}
    if (set(receipt) != {"command_id", "question_id", "point_id", "goal_id", "criteria"}
        or pending.get("question_id") != receipt["question_id"]
        or state.get("active_point_id") != receipt["point_id"]
        or not any(m.get("client_ref") == receipt["goal_id"] and any(
            p.get("id") == receipt["point_id"] for p in m.get("knowledge_points", []))
            for m in state["map"])
        or not isinstance(receipt["criteria"], list) or not receipt["criteria"]
        or any(not isinstance(c, str) for c in receipt["criteria"])):
        raise ValueError("invalid_submission_receipt")
    state = deepcopy(state)
    state["pending_question"] = None
    state["text_prompt"] = None
    state["attempts"].append({"question_id": receipt["question_id"],
        "knowledge_point_id": receipt["point_id"], "result": None, "independent": None, "correct": None,
        "assistance_used": None, "voided": False})
    if state.get("schedule"):
        state["schedule"]["next"] = None
    state["delta"] = [signed]
    return state
