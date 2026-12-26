"""Independent authorization and playback cursors per v2 request."""

from ..contracts import Failure
from . import row
from .delivery import deliver, protected_grant


def output(s, e, l, event, kind, g, *, negotiate=False):
    call, request = g["call_id"], event["requestId"]
    ids = (call, request)
    source = (event["playbackId"], event["deliveryId"], event["contentRev"])
    if kind in ("speak", "interrupted"):
        s.q(
            """INSERT INTO course_playback_requests(call_id,request_id,playback_id,delivery_id,content_rev)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (*ids, *source),
        )
    req = row(
        s,
        "SELECT * FROM course_playback_requests WHERE call_id=%s AND request_id=%s FOR UPDATE",
        ids,
    )
    if not req or source != (
        req["playback_id"],
        req["delivery_id"],
        req["content_rev"],
    ):
        return {"status": "stale"}
    if req["terminal"]:
        return {"status": "duplicate"}

    seq = event["seq"]
    if kind == "speak" and seq <= req["last_seq"]:
        return {"status": "duplicate"}
    # Cursor writes can arrive behind later authorization reads. Only a contiguous
    # prefix may advance (checked in deliver); cancellation always wins.
    # Reserve the sequence before the Memory round trip. A concurrent stop
    # can commit while validation is pending, but never resurrect the request.
    s.q(
        """UPDATE course_playback_requests SET last_seq=greatest(last_seq,%s),terminal=%s
              WHERE call_id=%s AND request_id=%s""",
        (seq, kind == "interrupted", *ids),
    )
    try:
        protected_grant(s, e, l, g, event, kind)
        with s.db.transaction():
            response = deliver(
                s, e, l, event, kind, g, checked=True, negotiate=negotiate
            )
            if kind == "speak" and response["contentRev"] != event["contentRev"]:
                raise Failure(412, "stale_version")
    except Failure:
        # Revoked, stale or interrupted before any PCM. Keep the terminal
        # marker even if confirmation of an earlier cursor is no longer allowed.
        response = {"status": "stale"}
    terminal = (
        kind == "interrupted"
        or response["status"] == "stale"
        or (response["status"] == "accepted" and event.get("complete", False))
    )
    s.q(
        """UPDATE course_playback_requests SET last_seq=greatest(last_seq,%s),terminal=terminal OR %s
              WHERE call_id=%s AND request_id=%s""",
        (seq, terminal, *ids),
    )
    return response
