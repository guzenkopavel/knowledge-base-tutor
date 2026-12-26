"""Real PostgreSQL with two API clients and a fault-controlled local supplier."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest

from services.knowledge_library import worker

from .test_isolation import RIGHTS, USE, denied, resource, scope, write

GRANTS = [*RIGHTS, "model", "enrich", "review"]


def configure(client, name, limit=1000, version=0, **extra):
    return write(
        client,
        "setBudget",
        {
            "budgetId": name,
            "limitMicros": limit,
            "currency": "USD",
            "expectedVersion": version,
            **extra,
        },
    )


@pytest.fixture
def scenario(clients, server):
    dsn = server[1]["KNOWLEDGE_LIBRARY_DSN"]
    p = clients["P"]
    cid = scope(clients, "shared", GRANTS)
    doc = {**resource(cid), "rights": [*RIGHTS, "model"]}
    source = write(p, "importRevision", doc)["ref"]
    configure(p, "total")
    configure(p, "course", parentBudgetId="total")
    request = {
        "collectionId": cid,
        "inputs": [source],
        "role": "explain",
        "format": "text",
        "purpose": "display",
        "language": "en",
        "depth": "intro",
        "policy": "local",
        "budgetId": "course",
        "signal": "request",
        "task": "generate",
    }
    return p, dsn, doc, request


def status(p, receipt):
    return p.call("operation", id=receipt["operationId"])


def job(receipt):
    return receipt["cost"]["workId"]


def wake(dsn, wid):
    with psycopg.connect(dsn) as db:
        db.execute(
            "UPDATE library_work SET available_at=now()-interval '1 second' WHERE id=%s",
            (wid,),
        )


def audit(dsn, wid):
    with psycopg.connect(dsn) as db:
        return db.execute(
            """SELECT state,reserved,charged,provider_key,result,
            (SELECT count(*) FROM library_synthetic_provider p WHERE p.provider_key=w.provider_key)
            FROM library_work w WHERE id=%s""",
            (wid,),
        ).fetchone()


def test_concurrent_requests_and_receipts(scenario, clients):
    p, dsn, _doc, request = scenario
    with ThreadPoolExecutor(2) as pool:
        one, two = pool.map(
            lambda signal: write(p, "enrich", {**request, "signal": signal}, signal),
            ["request", "curator"],
        )
    assert one["operationId"] != two["operationId"]
    assert job(one) == job(two)
    assert write(p, "enrich", request, "request") == one
    denied(write, p, "enrich", {**request, "depth": "advanced"}, "request", status=409)
    denied(status, clients["P2"], one)
    denied(status, clients["Q"], one)
    cancelled = p.call(
        "cancel", {"reason": "Изменён курс"}, key="cancel", id=one["operationId"]
    )
    assert cancelled["state"] == status(p, one)["state"] == "cancelled"
    assert status(p, cancelled) == cancelled
    assert status(p, two)["state"] == "accepted"
    with ThreadPoolExecutor(2) as pool:
        winners = list(
            pool.map(lambda _: worker.tick(dsn=dsn, work_id=job(two)), range(2))
        )
    assert sorted(winners) == [False, True]
    draft = status(p, two)
    assert draft["state"] == "review"
    assert draft["cost"]["chargedMicros"] == 100
    denied(p.call, "read", {**USE, "ref": draft["ref"]})
    assert p.call("read", {**USE, "ref": draft["ref"], "purpose": "review"})["text"]
    write(
        p,
        "review",
        {
            "action": "approve",
            "ref": draft["ref"],
            "linkId": draft["linkId"],
            "purpose": "display",
            "reason": "Проверено на примере",
        },
    )
    assert status(p, two)["state"] == "confirmed"
    assert status(p, one)["state"] == "cancelled"
    assert p.call("read", {**USE, "ref": draft["ref"]})["text"]
    third = write(p, "enrich", {**request, "signal": "sourceChanged"})
    assert third["state"] == "confirmed" and job(third) == job(two)
    assert audit(dsn, job(two))[-1] == 1


def test_budget_limits_crash_and_lease(scenario):
    p, dsn, _doc, request = scenario
    configure(p, "total", 80, 1)
    narration = {**request, "task": "narrate", "format": "audio"}
    receipt = write(p, "enrich", narration)
    other = write(p, "enrich", {**narration, "signal": "curator"})
    assert job(receipt) == job(other)
    p.call(
        "cancel",
        {"reason": "Расписание изменено"},
        key=uuid4().hex,
        id=other["operationId"],
    )
    wid = job(receipt)
    supplier = worker.SyntheticProvider(dsn, prices=(50, None))
    assert not worker.tick(supplier, dsn=dsn, work_id=wid)
    assert status(p, receipt)["reason"] == "price_unknown"
    wake(dsn, wid)
    supplier.prices = (70, 30)
    assert not worker.tick(supplier, dsn=dsn, work_id=wid)
    assert status(p, receipt)["reason"] == "insufficient_budget"
    assert audit(dsn, wid)[-1] == 0
    assert p.call("read", {**USE, "ref": request["inputs"][0]})["text"] == "Движение"
    configure(p, "total", 100, 2)
    original = worker.claim(dsn, supplier, work_id=wid)
    assert original["reserved"] == 100
    wake(dsn, wid)
    replacement = worker.claim(dsn, supplier, work_id=wid)
    assert replacement["generation"] == 2 and replacement["reserved"] == 100
    assert not worker.start_dispatch(dsn, original)
    assert worker.start_dispatch(dsn, replacement)
    ack = supplier.send(replacement["provider_key"], replacement["request"], 100)
    wake(dsn, wid)
    # Simulate a second worker taking over after supplier commit.
    fresh = worker.claim(dsn, supplier, work_id=wid)
    worker.settle(dsn, replacement, ack)
    worker.attach(dsn, replacement)
    assert audit(dsn, wid)[:3] == ("running", 0, 100)
    worker.run_lease(dsn, worker.SyntheticProvider(dsn), fresh)
    assert status(p, receipt)["state"] == "review"
    worker.settle(dsn, replacement, ack)
    assert audit(dsn, wid)[-1] == 1
    assert status(p, other)["state"] == "cancelled"
    with psycopg.connect(dsn) as db:
        assert db.execute(
            """SELECT reserved,spent FROM library_budgets WHERE app=%s
            AND id IN ('total','course')""",
            (original["app"],),
        ).fetchall() == [(0, 100), (0, 100)]


def test_unknown_receipt_and_late_revoke(scenario, clients):
    p, dsn, _doc, request = scenario
    receipt = write(p, "enrich", request, "same")
    wid = job(receipt)
    provider = worker.SyntheticProvider(
        dsn, lose_response=True, hide_receipt=True, charge=75
    )
    worker.tick(provider, dsn=dsn, work_id=wid)
    assert write(p, "enrich", request, "same")["state"] == "unknown"
    wake(dsn, wid)
    worker.tick(worker.SyntheticProvider(dsn), dsn=dsn, work_id=wid)
    state, reserved, charged, key, result, calls = audit(dsn, wid)
    assert (state, reserved, charged, result, calls) == ("unknown", 100, 0, None, 1)
    write(
        p,
        "setGrant",
        {
            "collectionId": request["collectionId"],
            "expectedPolicyRevision": 1,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
            "ref": request["inputs"][0],
            "rights": ["discover", "display"],
        },
    )
    denied(status, p, receipt)
    denied(write, p, "enrich", request, "same")
    provider.reveal(key)
    wake(dsn, wid)
    worker.tick(provider, dsn=dsn, work_id=wid)
    assert audit(dsn, wid) == ("stale", 0, 75, key, None, 1)
    assert p.call("read", {**USE, "ref": request["inputs"][0]})["text"] == "Движение"
    assert not worker.tick(provider, dsn=dsn, work_id=wid)


def test_no_merge_across_budgets_and_cancel_before_send(scenario):
    p, dsn, doc, request = scenario
    configure(p, "other", parentBudgetId="total")
    first = write(p, "enrich", request)
    second = write(p, "enrich", {**request, "budgetId": "other"})
    assert job(first) != job(second)
    lease = worker.claim(dsn, worker.SyntheticProvider(dsn), work_id=job(first))
    assert lease
    p.call("cancel", {"reason": "Остановить"}, key=uuid4().hex, id=first["operationId"])
    assert not worker.start_dispatch(dsn, lease)
    assert audit(dsn, job(first))[:3] == ("cancelled", 0, 0)
    assert status(p, second)["state"] == "accepted"
    write(p, "importRevision", {**doc, "revision": 2})
    assert not worker.tick(dsn=dsn, work_id=job(second))
    assert audit(dsn, job(second))[:3] == ("stale", 0, 0)


def test_correction_and_reuse_of_translation(scenario):
    p, dsn, doc, request = scenario
    cid = doc["collectionId"]
    common = {"language": "ru", "collectionId": cid, "rights": RIGHTS, "revision": 1}
    concept = write(
        p,
        "importRevision",
        {
            **common,
            "kind": "concept",
            "objectId": "privacy",
            "title": "Видимость",
            "aliases": [],
        },
    )["ref"]
    evidence = write(
        p,
        "importRevision",
        {**resource(cid), "kind": "source", "objectId": "case", "origin": "A-17"},
    )["ref"]
    target = write(
        p,
        "importRevision",
        {
            **common,
            "kind": "knowledge",
            "objectId": "A2",
            "title": "Запрет превью",
            "knowledge": {
                "concept": concept,
                "statement": "Скрывать текст и превью",
                "conditions": "Чужая сессия",
                "limits": "А-17",
                "knowledgeType": "rule",
                "evidence": [
                    {"source": evidence, "location": "p1", "basis": "Условия"}
                ],
            },
        },
    )["ref"]
    write(
        p,
        "review",
        {"ref": target, "purpose": "display", "action": "approve", "reason": "Сверено"},
    )
    request = {**request, "target": target, "role": "translation", "task": "translate"}

    def translate(text, decision):
        first = write(p, "enrich", request)
        second = write(p, "enrich", request)
        assert job(first) == job(second)
        worker.tick(
            worker.SyntheticProvider(dsn, text=text), dsn=dsn, work_id=job(first)
        )
        draft = status(p, first)
        assert draft["state"] == "review"
        write(
            p,
            "review",
            {
                "ref": draft["ref"],
                "linkId": draft["linkId"],
                "action": decision,
                "purpose": "display",
                "reason": "Сверка требования о превью",
            },
        )
        assert status(p, first)["state"] == status(p, second)["state"]
        return draft

    wrong = translate("Hide the text.", "reject")
    assert status(p, wrong)["state"] == "rejected"
    denied(p.call, "read", {**USE, "ref": wrong["ref"]})
    assert p.call("read", {**USE, "ref": target})["text"].startswith("Скрывать")
    fixed = translate("Hide both the text and preview.", "approve")
    assert job(fixed) != job(wrong)
    assert status(p, fixed)["state"] == "confirmed"
    entry = p.call(
        "resolve", {**USE, "refs": [target], "role": "translation", "language": "en"}
    )["items"][0]
    assert entry["item"]["coverage"]["covered"] == [fixed["linkId"]]
    assert len(entry["knowledge"]["evidence"]) == 1


def test_requester_permissions_and_no_cross_tenant_costs(scenario, clients):
    p, dsn, _, request = scenario
    first = write(p, "enrich", request)
    with psycopg.connect(dsn) as db:
        db.execute(
            "UPDATE credentials SET permissions=array_remove(permissions,'knowledge.budget') WHERE app_id=%s",
            (clients["Pid"],),
        )
    assert "cost" not in status(p, first)
    assert "cost" not in write(p, "enrich", request)
    denied(configure, p, "course", 2000, 1, status=403)
    denied(status, clients["P3"], first)
    with psycopg.connect(dsn) as db:
        db.execute(
            "DELETE FROM service_subject_grants WHERE app_id=%s AND user_id='same'",
            (clients["Pid"],),
        )
    assert not worker.tick(dsn=dsn, work_id=job(first))
    assert audit(dsn, job(first))[:3] == ("stale", 0, 0)
    assert audit(dsn, job(first))[-1] == 0


def test_revocation_between_dispatch_intent_and_supplier(
    scenario, clients, monkeypatch
):
    p, dsn, _, request = scenario
    operation = write(p, "enrich", request)
    start = worker.start_dispatch

    def revoke_after_intent(dsn, lease):
        assert start(dsn, lease)
        write(
            p,
            "setGrant",
            {
                "collectionId": request["collectionId"],
                "expectedPolicyRevision": 1,
                "recipient": {"application": clients["Pid"], "tenant": "school"},
                "ref": request["inputs"][0],
                "rights": ["discover", "display"],
            },
        )
        return True

    monkeypatch.setattr(worker, "start_dispatch", revoke_after_intent)
    worker.tick(dsn=dsn, work_id=job(operation))
    state, reserved, charged, _, result, count = audit(dsn, job(operation))
    assert (state, reserved, charged, result, count) == ("stale", 0, 0, None, 0)


def test_candidate_missing_content_never_publishes(scenario):
    p, dsn, _, request = scenario
    operation = write(p, "enrich", request)
    worker.tick(worker.SyntheticProvider(dsn, text=""), dsn=dsn, work_id=job(operation))
    result = status(p, operation)
    assert result["state"] == "rejected"
    assert result["reason"] == "invalid_candidate"
    assert "ref" not in result
    assert result["cost"]["chargedMicros"] == 100
    assert result["cost"]["reservedMicros"] == 0
