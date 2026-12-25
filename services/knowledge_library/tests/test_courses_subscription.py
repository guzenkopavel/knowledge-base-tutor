"""Two databases and a real Library HTTP server. No event required to block a read."""

from uuid import uuid4

import psycopg
import pytest

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import subscription
from services.courses.learning.library import Library
from services.courses.storage import connect

from .test_graph import decide, propose
from .test_isolation import RIGHTS, resource, scope, write


def test_lagging_subscription(server, clients, monkeypatch):
    p, q = clients["P"], clients["Q"]
    cid = scope(clients, "shared", [*RIGHTS, "review"])
    grant = {
        "collectionId": cid,
        "recipient": {"application": clients["Qid"], "tenant": "school"},
        "rights": RIGHTS,
        "expectedPolicyRevision": 1,
    }
    write(p, "setGrant", grant)
    concept = write(
        p,
        "importRevision",
        {
            "kind": "concept",
            "collectionId": cid,
            "objectId": "topic",
            "revision": 1,
            "title": "Ось",
            "aliases": [],
            "language": "ru",
            "rights": RIGHTS,
        },
    )["ref"]
    ref = write(p, "importRevision", resource(cid))["ref"]
    link = propose(p, ref, concept, "explain")
    decide(p, ref, linkId=link)
    placement = {
        "resource": ref,
        "knowledge": concept,
        "format": "text",
        "role": "explain",
        "purpose": "display",
        "language": "ru",
    }
    sub = uuid4().hex
    dsn = server[1]["KNOWLEDGE_LIBRARY_DSN"]
    with psycopg.connect(dsn) as db:
        db.execute(
            "INSERT INTO subscriptions(id,app,tenant,principal,subject) VALUES(%s,%s,'school','product','same')",
            (sub, clients["Pid"]),
        )
    import os

    for name in [*server[1]]:
        monkeypatch.setenv(name, os.getenv(name, ""))
    bootstrap("work-tests")
    a = seed()["actors"]["learner"]
    with connect() as db:
        actor = authorize(db, a["app_id"], a["tenant_id"], a["subject_id"], 1)
        subscription.track(db, actor, sub, "card", "citation", placement)
    assert subscription.reconcile(actor, p, sub) == 0
    library = Library(p, None, subscription=sub)
    assert library.read(placement)["text"]
    with connect() as db:
        assert db.execute(
            "SELECT bool_or(stale) FROM learning_dependencies WHERE subscription=%s",
            (sub,),
        ).fetchone() == (False,)
    revoke = {
        **grant,
        "rights": [],
        "expectedPolicyRevision": 2,
        "ref": ref,
        "recipient": {"application": clients["Pid"], "tenant": "school"},
    }
    write(p, "setGrant", revoke)
    with pytest.raises(Failure):
        library.read(placement, 2)
    assert Library(q, None).read(placement)["text"]
    batch = p.call("events", id=sub, after=0)["events"]
    assert subscription.catch_up(actor, p, sub) == 1
    with connect() as db:
        assert subscription.accept(db, actor, sub, batch) == 1
        assert db.execute(
            "SELECT bool_and(stale) FROM learning_dependencies WHERE subscription=%s",
            (sub,),
        ).fetchone() == (True,)
    write(p, "setGrant", {**revoke, "expectedPolicyRevision": 3, "rights": RIGHTS})
    with psycopg.connect(dsn) as db:
        db.execute(
            "DELETE FROM library_events WHERE subscription=%s AND sequence=2", (sub,)
        )
    assert subscription.catch_up(actor, p, sub) == 2
    assert library.read(placement)["text"]
