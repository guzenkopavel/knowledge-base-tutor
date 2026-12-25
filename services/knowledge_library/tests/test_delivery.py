import secrets
from hashlib import sha256
from uuid import uuid4

import psycopg

from services.common.register import register
from services.knowledge_library.client import Client

from .test_isolation import RIGHTS, USE, denied, resource, scope, write


def test_revocation_after_first_chunk(clients, server):
    p, q = clients["P"], clients["Q"]
    cid = scope(clients, "shared")
    grant = {
        "collectionId": cid,
        "recipient": {"application": clients["Qid"], "tenant": "school"},
        "rights": RIGHTS,
        "expectedPolicyRevision": 1,
    }
    write(p, "setGrant", grant)
    original = write(p, "importRevision", resource(cid))["ref"]
    child = write(
        p,
        "importRevision",
        {**resource(cid), "objectId": "child", "dependencies": [original]},
    )["ref"]
    independent = write(p, "importRevision", {**resource(cid), "objectId": "other"})[
        "ref"
    ]
    sub = uuid4().hex
    with psycopg.connect(server[1]["KNOWLEDGE_LIBRARY_DSN"]) as db:
        db.execute(
            "INSERT INTO subscriptions(id,app,tenant,principal,subject) VALUES(%s,%s,'school','product','same')",
            (sub, clients["Pid"]),
        )
    items = [{**USE, "ref": ref} for ref in [original, child, independent]]
    snapshot = p.call("snapshot", {"items": items}, id=sub)
    assert [x["status"] for x in snapshot["items"]] == ["available"] * 3
    denied(q.call, "events", id=sub, after=0)
    read = {**items[0], "limit": 3}
    first = p.call("read", read)
    assert first["text"] == "Дви"
    write(
        p,
        "setGrant",
        {
            **grant,
            "expectedPolicyRevision": 2,
            "rights": [],
            "ref": original,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
        },
    )
    denied(p.call, "read", {**read, "offset": first["nextOffset"]})
    denied(p.call, "read", items[1])
    assert p.call("read", items[2])["text"] == "Движение"
    assert q.call("read", items[1])["text"] == "Движение"
    batch = p.call("events", id=sub, after=0)
    assert batch == p.call("events", id=sub, after=0)
    assert batch["nextCursor"] == 1 and batch["events"][0]["type"] == "resource.revoked"
    with psycopg.connect(server[1]["KNOWLEDGE_LIBRARY_DSN"]) as db:
        db.execute(
            "DELETE FROM library_events WHERE subscription=%s AND sequence=1", (sub,)
        )
    denied(p.call, "events", id=sub, after=0, status=409)
    recovered = p.call("snapshot", {"items": items}, id=sub)
    assert [x["status"] for x in recovered["items"]] == [
        "unavailable",
        "unavailable",
        "available",
    ]
    assert p.call("events", id=sub, after=recovered["sequence"])["events"] == []


def test_three_projections(clients, server):
    p = clients["P"]
    rights = [*RIGHTS, "review", "evaluate", "assess", "model"]
    cid = scope(clients, "tenant", rights)
    doc = {
        **resource(cid),
        "rights": rights,
        "evaluation": {"key": "closed", "explanation": "checked"},
        "asset": {
            "kind": "inline",
            "text": "tasksolution",
            "representation": "original",
        },
        "fragments": [
            {
                "fragmentId": "task",
                "classification": "prompt",
                "locator": {"unit": "char", "start": 0, "end": 4},
            },
            {
                "fragmentId": "explain",
                "classification": "solution",
                "locator": {"unit": "char", "start": 4, "end": 12},
            },
        ],
    }
    ref = write(p, "importRevision", doc)["ref"]
    payload = {**USE, "ref": ref, "purpose": "assess"}
    denied(p.call, "read", payload)
    assert (
        p.call("read", {**payload, "ref": {**ref, "fragmentId": "task"}})["text"]
        == "task"
    )
    solution = {**ref, "fragmentId": "explain"}
    denied(p.call, "read", {**payload, "ref": solution, "purpose": "model"})
    assert (
        p.call("read", {**payload, "ref": solution, "purpose": "review"})["text"]
        == "solution"
    )
    denied(p.call, "read", {**payload, "purpose": "evaluate"}, status=403)
    token = secrets.token_hex(32)
    with psycopg.connect(server[1]["KNOWLEDGE_LIBRARY_DSN"]) as db:
        register(
            db,
            {
                "app_id": clients["Pid"],
                "config_revision": 1,
                "config": {},
                "tenants": ["school"],
                "credential": {
                    "sha256": sha256(token.encode()).hexdigest(),
                    "principal": "evaluator",
                    "permissions": ["knowledge.evaluate", "knowledge.read"],
                    "tenants": ["school"],
                },
            },
        )
    with Client(server[0], token, "school") as evaluator:
        assert (
            evaluator.call("read", {**payload, "purpose": "evaluate"})["key"]
            == "closed"
        )


def test_owner_outage():
    import httpx

    def unavailable(request):
        raise httpx.ConnectError("offline")

    with Client(
        "http://localhost",
        "synthetic",
        "school",
        transport=httpx.MockTransport(unavailable),
    ) as disconnected:
        denied(
            disconnected.call,
            "read",
            {**USE, "ref": {"collectionId": "c", "objectId": "x", "revision": 1}},
            status=503,
        )
