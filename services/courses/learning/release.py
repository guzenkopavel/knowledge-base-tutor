"""Release switches are independent of A1 and the voice protocol version."""

import os

from ..contracts import Failure


def writable():
    return os.getenv("COURSES_LEARNING_READONLY") != "1"


def deeptutor_live():
    """Independent live-provider gate; pinned editions never fall back to A1."""
    return os.getenv("COURSES_DEEPTUTOR_ENABLED", "1") == "1"


def require_deeptutor():
    if not deeptutor_live():
        raise Failure(409, "paused")


def enabled(action):
    if action not in {"enroll", "publish"}:
        raise ValueError("unknown release gate")
    return writable() and os.getenv(f"COURSES_LEARNING_{action.upper()}", "1") == "1"


def require(action):
    if not enabled(action):
        raise Failure(409, "paused")


def pilot(request, actor):
    if actor.owner not in getattr(request.app.state, "learning_actors", ()):
        raise Failure(404, "unavailable")
