"""One authorized semantic read per course-context request, no shared result cache."""
import math
import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from threading import BoundedSemaphore
from time import monotonic

import requests

from services.common.course_timing import span, wrap
from services.memory.hindsight import Hindsight

_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="course-recall")
_capacity = BoundedSemaphore(2)


def seconds(name, default):
    try:
        value = float(os.getenv(name, str(default)))
        if math.isfinite(value) and 0 < value <= 120:
            return value
    except ValueError:
        pass
    return default


@dataclass(frozen=True)
class Search:
    url: str
    bank: str
    query: str
    deadline: float
    read_timeout: float


def recall(search):
    with span("recall"):
        try:
            remaining = search.deadline - monotonic()
            if remaining <= 0.08:
                return set(), "unavailable"
            client = Hindsight(search.url, timeout=(0.08, min(remaining - 0.08, search.read_timeout)))
            documents = set(client.recall_document_ids(search.bank, search.query))
            if monotonic() > search.deadline:
                return set(), "unavailable"
            return documents, "ready" if documents else "empty"
        except (requests.RequestException, ValueError, TypeError):
            return set(), "unavailable"


def _submit(search):
    if not _capacity.acquire(blocking=False):
        return None
    try:
        # Only the tracing tuple and immutable search parameters cross the
        # thread boundary. A database connection stays on its owning thread.
        job = _workers.submit(wrap(recall), search)
    except RuntimeError:
        _capacity.release()
        return None
    job.add_done_callback(lambda _: _capacity.release())
    return job


def read_pair(search, capture_profile, parallel):
    job = _submit(search) if parallel and search else None
    try:
        with span("capture"):
            profile = capture_profile()
        if search is None:
            return profile, set(), "disabled"
        if job is None:
            with span("serial_search"):
                return profile, *recall(search)
        with span("join_search"):
            try:
                return profile, *job.result(timeout=max(0, search.deadline - monotonic()))
            except TimeoutError:
                return profile, set(), "unavailable"
    finally:
        if job is not None:
            job.cancel()  # running sockets retain capacity until their callback
