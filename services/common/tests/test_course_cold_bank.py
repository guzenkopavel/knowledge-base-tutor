"""Bounded cold-bank readiness hint. No external services required."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
import pytest

from services.memory import course_cold_bank as cold


class Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class DB:
    def __init__(self, history=False, candidate=True, ready_after=2, fail=False):
        self.info = SimpleNamespace(transaction_status=psycopg.pq.TransactionStatus.IDLE)
        self.history, self.candidate, self.ready_after, self.fail = history, candidate, ready_after, fail
        self.open, self.probes, self.candidates = False, 0, 0

    @contextmanager
    def transaction(self):
        assert not self.open
        self.open = True
        try:
            yield
        finally:
            self.open = False

    def execute(self, query, args=None):
        assert self.open
        if self.fail:
            raise psycopg.OperationalError("synthetic")
        if "set_config" in query:
            return Result(None)
        if "memory_event_sources" in query:
            self.candidates += 1
            assert args == ("session", "app", "tenant", "user", "persona", "principal", "scene", "branch", "bank")
            return Result((1,) if self.candidate else None)
        if "memory_engine_jobs" in query:
            self.probes += 1
            assert args == ("bank",)
            return Result((1,) if self.history or self.probes >= self.ready_after + 1 else None)
        raise AssertionError(query)


IDENTITY = SimpleNamespace(permissions={"event.write"}, principal="principal")
SCOPE = ("app", "tenant", "user", "persona")


def test_wait_only_for_cold_candidate_and_release_transactions():
    db = DB()
    clock = [0.0]

    def sleep(seconds):
        assert not db.open
        clock[0] += seconds

    with patch.object(cold, "monotonic", lambda: clock[0]), patch.object(cold, "sleep", sleep):
        assert cold.wait_for_bank(db, IDENTITY, "session", SCOPE, ("scene", "branch"), "bank", 1)
    assert db.candidates == 1 and db.probes == 3
    assert clock[0] == pytest.approx(.02)


@pytest.mark.parametrize("db", [DB(history=True), DB(candidate=False)])
def test_hot_or_no_candidate_does_not_wait(db):
    with patch.object(cold, "sleep", side_effect=AssertionError("unexpected sleep")):
        assert not cold.wait_for_bank(db, IDENTITY, "session", SCOPE, ("scene", "branch"), "bank", float("inf"))


def test_deadline_and_permission_gate():
    db = DB()
    with patch.object(cold, "monotonic", return_value=1):
        assert not cold.wait_for_bank(db, IDENTITY, "session", SCOPE, ("scene", "branch"), "bank", 1.09)
        assert not cold.wait_for_bank(db, SimpleNamespace(permissions=set()), "session", SCOPE, ("scene", "branch"), "bank", 5)
    assert db.probes == 0


def test_wait_capped_and_network_budget_reserved():
    db = DB(ready_after=1000)
    clock = [1.0]

    def sleep(seconds):
        assert not db.open
        clock[0] += seconds

    with patch.object(cold, "monotonic", lambda: clock[0]), patch.object(cold, "sleep", sleep):
        assert cold.wait_for_bank(db, IDENTITY, "session", SCOPE, ("scene", "branch"), "bank", 1.17)
    assert clock[0] == pytest.approx(1.07)


def test_error_does_not_claim_readiness():
    db = DB(fail=True)
    assert cold.wait_for_bank(db, IDENTITY, "session", SCOPE, ("scene", "branch"), "bank", float("inf"))
    assert not db.open


def test_flag_is_off_by_default(monkeypatch):
    monkeypatch.delenv("MEMORY_COURSE_COLD_BANK_WAIT", raising=False)
    assert not cold.enabled()
    monkeypatch.delenv("MEMORY_ENGINE_WAKEUP", raising=False)
    monkeypatch.setenv("MEMORY_COURSE_COLD_BANK_WAIT", "1")
    assert not cold.enabled()
    monkeypatch.setenv("MEMORY_ENGINE_WAKEUP", "1")
    assert cold.enabled()
