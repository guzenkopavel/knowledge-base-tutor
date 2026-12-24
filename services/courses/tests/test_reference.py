import json
import socket
from uuid import uuid4

import pytest

from services.courses.catalog import CONTRACTS
from services.courses.engine import Command
from services.courses.engine.reference import ReferenceAdapter, make_engine


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("Reference implementation must run offline")

    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


@pytest.fixture
def edition():
    return json.loads((CONTRACTS / "manifest.a1.json").read_text())


def cmd(action, gen=1, **payload):
    return Command(
        action=action,
        operation_id=uuid4().hex,
        step_id=uuid4().hex,
        scope="scope",
        enrollment_id="e-1",
        generation=gen,
        expected_version=0,
        payload=payload,
    )


def test_offline_restart(tmp_path, edition):
    e = make_engine(tmp_path)
    assert e.execute(cmd("validateEdition", manifest=edition)).state == "confirmed"
    assert (
        e.execute(
            cmd("validateEdition", manifest={**edition, "schemaVersion": "2"})
        ).state
        == "rejected"
    )
    e.execute(cmd("bindEnrollment", manifest=edition))
    cafe, hotel = edition["lessons"]

    def prepare(aid, task):
        return e.execute(cmd("prepareTask", attemptId=aid, activity=task))

    assert prepare("a", hotel["activities"][0]).state == "rejected"
    assert prepare("a", cafe["activities"][0]).state == "confirmed"
    c = cmd("evaluate", attemptId="a", text="Excuse me, could we please get some tea?")
    first = e.execute(c)
    assert first.data["activityId"] == "hotel.towels"
    e = make_engine(tmp_path)
    assert e.execute(c) == first
    assert (
        e.execute(
            c.model_copy(
                update={
                    "action": "reconcile",
                    "payload": {"originalAction": "evaluate"},
                }
            )
        )
        == first
    )
    assert (
        e.execute(
            c.model_copy(update={"payload": {"attemptId": "a", "text": "Tea"}})
        ).reason
        == "key_reused"
    )
    assert e.execute(cmd("readPath", gen=2)).state == "rejected"
    assert (
        e.execute(cmd("readPath").model_copy(update={"scope": "neighbor"})).state
        == "rejected"
    )
    assert prepare("b", hotel["activities"][0]).state == "confirmed"
    skipped = e.execute(cmd("skip", attemptId="b"))
    assert (
        skipped.data["criteria"] == {} and skipped.data["activityId"] == "hotel.pillows"
    )
    assert prepare("c", hotel["activities"][1]).state == "confirmed"
    result = e.execute(
        cmd("evaluate", attemptId="c", text="May we order three extra pillows, please?")
    )
    assert result.data["activityId"] is None and len(result.data["credit"]) == 2
    assert (
        e.execute(cmd("invalidate", attemptId="a", reason="correction")).data[
            "activityId"
        ]
        == "cafe.order"
    )
    assert prepare("d", cafe["activities"][0]).state == "confirmed"


@pytest.mark.parametrize("exact", [True, False])
def test_transfer_and_revoke(tmp_path, edition, exact):
    e = ReferenceAdapter(tmp_path, exact=exact)
    s = json.loads((CONTRACTS / "engine.examples.json").read_text())["Snapshot"]
    s.update(criteria=edition["criteria"], goals=edition["goals"])
    p = {"manifest": edition, "snapshot": s}
    assert e.execute(cmd("validateImport", 2, **p)).data["exact"] is exact
    restore = cmd("restore", 2, **p)
    assert e.execute(restore) == e.execute(restore)
    assert e.execute(cmd("verify", 2, **p)).state == "confirmed"
    if exact:
        result = e.execute(
            cmd("evaluate", 2, attemptId="a-1", text="Can I have tea, please?")
        )
        assert (
            result.data["criteria"] == {"polite-request": "met"}
            and result.data["credit"] == []
        )
        assert result.data["activityId"] == "cafe.water"
    else:
        assert (
            e.execute(
                cmd("evaluate", 2, attemptId="a-1", text="Can I have tea, please?")
            ).state
            == "rejected"
        )
        assert (
            e.execute(
                cmd(
                    "prepareTask",
                    2,
                    attemptId="a-2",
                    activity=edition["lessons"][0]["activities"][1],
                )
            ).state
            == "confirmed"
        )
    e.execute(cmd("revoke", 2))
    assert e.execute(restore).state == "rejected"
    e.execute(cmd("erase", 2))
    assert e.execute(cmd("bindEnrollment", 2, manifest=edition)).state == "rejected"


def test_imported_deadlines_after_review(tmp_path, edition):
    adapter = make_engine(tmp_path)
    snap = json.loads((CONTRACTS / "engine.examples.json").read_text())["Snapshot"]
    due = {"polite-request": "2026-12-25T13:00:00+00:00"}
    snap.update(
        criteria=edition["criteria"],
        goals=edition["goals"],
        stage="in_lesson",
        assistance=[],
        current=None,
        nextActivityId=None,
        attempts=[
            {
                "attemptId": "c",
                "activityId": "cafe.order",
                "status": "confirmed",
                "due": due,
            },
            {
                "attemptId": "h",
                "activityId": "hotel.pillows",
                "status": "confirmed",
                "due": {"quantity": "2026-12-27T15:00:00+00:00"},
            },
        ],
    )
    restored = adapter.execute(cmd("restore", 2, manifest=edition, snapshot=snap))
    assert restored.state == "confirmed"
    assert adapter.execute(cmd("readPath", 2)).data["activityId"] is None
    result = adapter.execute(cmd("invalidate", 2, attemptId="h", reason="correction"))
    assert result.data["activityId"] == "hotel.towels"
    assert adapter.execute(cmd("readPath", 2)).data["dueAt"] == due
