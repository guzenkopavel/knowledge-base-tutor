"""Best-effort post-response hint. The durable spool remains authoritative."""
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import BoundedSemaphore

from .operation_wait import lifespan
from ..storage import E, connect
from ..interaction.dispatch import pump


class AssessmentDispatch:
    def __init__(self, slots=2, *, assessment=True, confirmed=False):
        self.slots = BoundedSemaphore(slots)
        self.pool = ThreadPoolExecutor(max_workers=slots, thread_name_prefix="course-dispatch")
        self.assessment_enabled = assessment
        self.confirmed_enabled = confirmed

    def _submit(self, work):
        if not self.slots.acquire(blocking=False):
            return False
        try:
            future = self.pool.submit(work)
        except RuntimeError:
            self.slots.release()
            return False

        def done(f):
            self.slots.release()
            if not f.cancelled():
                f.exception()
        future.add_done_callback(done)
        return True

    def offer(self, hint):
        if not self.assessment_enabled:
            return False

        def work():
            app, tenant, subject, eid, agent, scene, source = hint
            if not scene.startswith("assessment-"):
                return
            with connect() as db:
                row = db.execute(
                    f"""SELECT 1 FROM memory_dispatch WHERE {E}
                    AND agent_id=%s AND scene_id=%s AND source_id=%s
                    AND purpose='role' AND state='queued'""",
                    (app, tenant, subject, eid, agent, scene, source),
                ).fetchone()
            if row:
                pump(source)
        return self._submit(work)

    def offer_confirmed(self, owner_source, role, deadline):
        from cryptography.exceptions import InvalidTag
        from ..interaction.dispatch import unseal

        if not self.confirmed_enabled or role not in ("agent", "user"):
            return False

        def work():
            from time import monotonic
            if monotonic() >= deadline:
                return
            with connect() as db:
                row = db.execute(
                    f"SELECT ciphertext FROM memory_dispatch WHERE {E} AND source_id=%s AND state='queued'",
                    owner_source,
                ).fetchone()
            if not row or not row[0]:
                return
            try:
                payload = unseal(owner_source[0], owner_source[-1], row[0])
            except (InvalidTag, ValueError, KeyError, TypeError):
                return
            if payload.get("role") != role:
                return
            if role == "agent" and payload.get("confirmed") not in ("played", "shown"):
                return
            if role == "user" and not payload.get("complete"):
                return
            if monotonic() < deadline:
                pump(owner_source[-1])
        return self._submit(work)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


@asynccontextmanager
async def assessment_lifespan(app):
    async with lifespan(app):
        app.state.assessment_dispatch = None
        assessment = os.getenv("COURSES_ASSESSMENT_EARLY_DISPATCH") == "1"
        confirmed = os.getenv("COURSES_CONFIRMED_PREDECESSOR_DISPATCH") == "1"
        if assessment or confirmed:
            app.state.assessment_dispatch = AssessmentDispatch(assessment=assessment, confirmed=confirmed)
        try:
            yield
        finally:
            pool = app.state.assessment_dispatch
            app.state.assessment_dispatch = None
            if pool:
                pool.close()
