"""One PostgreSQL listener per API process. Notifications only invalidate snapshots."""

import asyncio
import os
from contextlib import asynccontextmanager, suppress

import psycopg
from fastapi import Response
from starlette.concurrency import run_in_threadpool

from ..contracts import Failure
from ..interaction import live_enabled
from ..storage import Store, U, connect, digest
from .auth import require, resolve

MAX_WAITERS = 256
WAIT_SECONDS = 2.0


def enabled():
    return live_enabled() and os.getenv("COURSES_WAIT_DISABLED") != "1"


def snapshot(token, op):
    with connect() as db:
        s = Store(db, resolve(db, token))
        record = s.q(
            f"""SELECT grant_name,eid,state,receipt,reason_code,e.version,e.doc->>'editionId'
                FROM operations JOIN enrollments e USING(app_id,tenant_id,subject_id,eid)
                WHERE {U} AND op=%s""",
            (*s.u, op),
        ).fetchone()
        if not record or not record[1]:
            raise Failure()
        grant, eid, state, receipt, reason, version, edition = record
        require(s.actor, grant)
        if not s.accessible(edition):
            raise Failure()
        if reason == "requires_review" and state == "reconciling":
            state = reason
        if "operationId" not in receipt:
            receipt = {"operationId": op, "enrollmentId": eid}
        operation = {**receipt, "state": state}
        return {
            "operation": operation,
            "enrollmentVersion": version,
            "cursor": digest([s.u, op, operation, version]),
        }


class Listener:
    def __init__(self):
        self.waiters = {}
        self.backend_pid = None
        self.ready = False

    async def listen(self):
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    os.environ["COURSES_DSN"],
                    autocommit=True,
                    connect_timeout=3,
                ) as conn:
                    await conn.execute("LISTEN course_operation")
                    self.backend_pid = conn.info.backend_pid
                    self.ready = True
                    async for message in conn.notifies():
                        for event in self.waiters.get(message.payload, ()):
                            event.set()
            except (psycopg.Error, OSError):
                pass
            finally:
                self.ready = False
                for events in self.waiters.values():
                    for event in events:
                        event.set()
            await asyncio.sleep(0.5)

    async def wait(self, request, token):
        if not enabled():
            raise Failure()
        op = request.path_params["id"]
        after = request.query_params.get("after")
        if after is not None and not 1 <= len(after) <= 256:
            raise Failure(422, "invalid_input")
        # Subscribe before reading. A commit racing the read either sets the
        # event or is already present in the first snapshot.
        if sum(map(len, self.waiters.values())) >= MAX_WAITERS:
            raise Failure(501)
        key = digest(op)
        signal = asyncio.Event()
        self.waiters.setdefault(key, set()).add(signal)
        try:
            result = await run_in_threadpool(snapshot, token, op)
            if result["cursor"] != after:
                return result
            if not self.ready:
                raise Failure(501)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + WAIT_SECONDS
            while not signal.is_set() and (remaining := deadline - loop.time()) > 0:
                if await request.is_disconnected():
                    return Response(status_code=204)
                with suppress(TimeoutError):
                    await asyncio.wait_for(signal.wait(), min(remaining, 0.2))
            result = await run_in_threadpool(snapshot, token, op)
            if result["cursor"] == after:
                return Response(status_code=204)
            return result
        finally:
            self.waiters[key].discard(signal)
            if not self.waiters[key]:
                del self.waiters[key]


@asynccontextmanager
async def lifespan(app):
    # Only the v2 media channel uses these connections. A new transaction,
    # session and grant check on every packet. No cached identity or payload.
    pool = None
    slots = int(os.getenv("COURSES_MEDIA_CONNECTIONS", "6")) if live_enabled() else 0
    if not 0 <= slots <= 16:
        raise ValueError("Invalid media pool size")
    if slots and os.getenv("COURSES_DSN") and os.getenv("COURSES_VOICE_SECRET"):
        from psycopg_pool import ConnectionPool

        pool = ConnectionPool(
            os.environ["COURSES_DSN"],
            min_size=min(2, slots),
            max_size=slots,
            max_waiting=32,
            timeout=1,
            open=False,
            kwargs={"connect_timeout": int(os.getenv("COURSES_DB_TIMEOUT", "4"))},
        )
        pool.open()
        app.state.media = pool
    listener = app.state.operations
    task = asyncio.create_task(listener.listen()) if enabled() else None
    try:
        yield
    finally:
        if pool is not None:
            del app.state.media
            await run_in_threadpool(pool.close)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if (os.getenv("COURSES_PILOT") == "1" and os.getenv("LEARNING_LAB_POOL") == "1"
                and os.getenv("COURSES_DSN")):
            from services.common.pilot_pool import close_pool

            await run_in_threadpool(close_pool, os.environ["COURSES_DSN"])
