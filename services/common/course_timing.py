"""Opt-in pilot spans. No payload, URL, subject or database identifiers."""
import json
import hmac
import hashlib
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import monotonic_ns
from uuid import uuid4

_current = ContextVar("course_trace", default=None)
HEADER = "X-Persea-Pilot-Trace"


@contextmanager
def trace(service, incoming=None):
    if os.getenv("COURSES_TIMINGS") != "1":
        yield
        return
    code = incoming if incoming and re.fullmatch("[0-9a-f]{32}", incoming) else uuid4().hex
    token = _current.set((service, code, monotonic_ns()))
    try:
        yield
    finally:
        _current.reset(token)


def code():
    current = _current.get()
    return current[1] if current else None


def alias(key):
    salt = os.getenv("COURSE_PILOT_TRACE_SALT")
    if os.getenv("COURSES_TIMINGS") != "1" or not salt or len(salt.encode()) < 32:
        return None
    return hmac.new(salt.encode(), key.encode(), hashlib.sha256).hexdigest()[:32]


def wrap(fn):
    """Carry only the pilot trace tuple into an executor worker."""
    current = _current.get()

    @wraps(fn)
    def run(*args, **kwargs):
        token = _current.set(current)
        try:
            return fn(*args, **kwargs)
        finally:
            _current.reset(token)

    return run


@contextmanager
def span(stage):
    current = _current.get()
    if not current:
        yield
        return
    start = monotonic_ns()
    ok = False
    try:
        yield
        ok = True
    finally:
        emit(stage, start, ok=ok)


def emit(stage, start=None, *, ok=True, size=None):
    current = _current.get()
    if not current:
        return
    service, turn, origin = current
    end = monotonic_ns()
    data = dict(service=service, trace=turn, stage=stage, ok=ok,
                offset_us=((start or end) - origin) // 1000, duration_us=(end-(start or end)) // 1000)
    if type(size) is int and size >= 0:
        data["size"] = size
    print("course_span", json.dumps(data, separators=(",", ":")), flush=True)
