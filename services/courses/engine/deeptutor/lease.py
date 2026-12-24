"""One idle native process per pilot worker, never shared across bindings."""

import atexit
import fcntl
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from .runtime import config, runtime


def signature():
    import hashlib

    key, model = config()
    return (
        hashlib.sha256(key.encode()).digest(),
        model,
        os.getenv("COURSES_TUTOR_FAST"),
        os.getenv("COURSES_DEEPTUTOR_ROOT"),
    )


def enabled():
    return (
        os.getenv("COURSES_LIVE_DIALOGUE") == "1"
        and os.getenv("COURSES_WARM_TUTOR") == "1"
    )


class Lease:
    def __init__(self, folder, command):
        self.folder = folder
        self.stack = ExitStack()
        self.value = None
        self.tail = None
        self.signature = None
        self.attempt = None
        self.expires = 0
        self.binding = (command.scope, command.enrollment_id, command.generation)
        self.authorized = None
        try:
            self.lock = self.stack.enter_context((folder / "lock").open("a"))
            deadline = time.monotonic() + 6
            while True:
                try:
                    fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    # A transfer or cleanup process must be able to evict an
                    # idle lease without interrupting an in-flight operation.
                    if (
                        command.action
                        not in {"revoke", "erase", "exportState", "readPath", "verify"}
                        or time.monotonic() >= deadline
                    ):
                        raise
                    (folder / "release").touch()
                    time.sleep(0.05)
            (folder / "release").unlink(missing_ok=True)
        except BaseException:
            self.close()
            raise

    def open(self, manifest, digest, op):
        if self.value is None:
            self.signature = (signature(), digest(manifest))
            self.value = self.stack.enter_context(
                runtime(self.folder / "tutor", self.lock.fileno(), op)
            )
        elif self.signature != (signature(), digest(manifest)):
            raise RuntimeError("tutor_configuration_changed")
        _, _, server, audit = self.value
        audit.clear()
        server.operation = op
        server.required = {}
        server.allow_quiz = False
        server.active = True
        return self.value

    def pause(self, command):
        _, _, server, audit = self.value
        server.active = False
        server.allow_quiz = False
        server.required = {}
        audit.clear()
        self.attempt = command.payload["attemptId"]
        self.expires = time.monotonic() + 90

    def expired(self):
        return (
            time.monotonic() >= self.expires
            or not enabled()
            or (self.folder / "release").exists()
            or self.value[2].child.poll() is not None
            or self.signature[0] != signature()
            or (self.authorized is not None and not self.authorized())
        )

    def close(self):
        self.stack.close()


class Pool:
    def __init__(self):
        self.idle = None
        self.guard = threading.Lock()
        self.background = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="native-finish"
        )
        self.pending = {}

    def drain(self, entry):
        # Never detach the home from its flock. A second command for that
        # home must observe the terminal turn before it can load the journal.
        def finish():
            try:
                entry.tail()
            finally:
                entry.close()

        with self.guard:
            self.pending = {k: v for k, v in self.pending.items() if not v.done()}
            if len(self.pending) < 2:
                self.pending[entry.folder] = self.background.submit(finish)
                return
        finish()

    def take(self, folder, command):
        with self.guard:
            pending = self.pending.pop(folder, None)
        if pending:
            pending.result()
        with self.guard:
            entry = self.idle
            if entry and entry.folder == folder:
                self.idle = None
                try:
                    if (
                        command.action in {"evaluate", "skip"}
                        and entry.binding
                        == (command.scope, command.enrollment_id, command.generation)
                        and entry.attempt == command.payload.get("attemptId")
                        and not entry.expired()
                    ):
                        return entry
                except (OSError, RuntimeError):
                    pass
                entry.close()
        return Lease(folder, command)

    def put(self, entry, command):
        with self.guard:
            self._clear()
            entry.pause(command)
            self.idle = entry
            timer = threading.Thread(target=self._watch, args=(entry,), daemon=True)
            timer.start()

    def _watch(self, entry):
        while True:
            time.sleep(0.25)
            with self.guard:
                if self.idle is not entry:
                    return
                try:
                    if not entry.expired():
                        continue
                except (OSError, RuntimeError):
                    pass
                self._clear()
                return

    def _clear(self):
        if self.idle:
            self.idle.close()
            self.idle = None

    def close(self):
        with self.guard:
            self._clear()
        self.background.shutdown()


pool = Pool()
atexit.register(pool.close)
