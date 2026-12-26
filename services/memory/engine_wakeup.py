"""Best-effort post-commit hints; the durable outbox remains authoritative."""
import os
import threading
import time

import psycopg
from psycopg import sql

CHANNEL = 'persea_memory_engine_wakeup_v1'


def enabled():
    return os.getenv('MEMORY_ENGINE_WAKEUP') == '1'


def _send(connect, channel):
    try:
        with connect() as db:
            db.execute('SELECT pg_notify(%s, %s)', (channel, ''))
        return True
    except (psycopg.Error, OSError):
        return False  # Ordinary polling recovers a missed hint.


class Sender:
    """One bounded, coalescing signal per process; no request or payload retained."""
    def __init__(self, connect, channel=CHANNEL):
        self.connect, self.channel = connect, channel
        self.pending = threading.Event()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name='memory-wakeup')
        self.thread.start()

    def nudge(self):
        if not self.stopping.is_set():
            self.pending.set()

    def _run(self):
        while True:
            self.pending.wait()
            self.pending.clear()
            if self.stopping.is_set():
                return
            _send(self.connect, self.channel)

    def close(self):
        self.stopping.set()
        self.pending.set()
        self.thread.join(timeout=0.2)



def after_append(sender, receipt):
    """Only a new committed source needs a hint. Never pass its data to the sender."""
    if sender is not None and receipt.get('applied') == 'accepted':
        sender.nudge()


class Listener:
    """Dedicated autocommit connection; payloads are never used."""
    def __init__(self, dsn, channel=CHANNEL):
        self.dsn, self.channel, self.db = dsn, channel, None
        self.last_hint = 0.0

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def wait(self, timeout=1.0):
        if self.db is None:
            try:
                self.db = psycopg.connect(self.dsn, autocommit=True, connect_timeout=2)
                self.db.execute(sql.SQL('LISTEN {}').format(sql.Identifier(self.channel)))
                return True  # Rescan after reconnect, including missed hints.
            except (psycopg.Error, OSError):
                self.close()
                time.sleep(timeout)
                return False
        try:
            hint = next(self.db.notifies(timeout=timeout, stop_after=1), None)
            if hint is None:
                return False
            # Bound rescan frequency even if another DB user floods the channel.
            remaining = 0.05 - (time.monotonic() - self.last_hint)
            if remaining > 0:
                time.sleep(remaining)
            self.last_hint = time.monotonic()
            return True
        except (psycopg.Error, OSError):
            self.close()
            time.sleep(timeout)
            return False
