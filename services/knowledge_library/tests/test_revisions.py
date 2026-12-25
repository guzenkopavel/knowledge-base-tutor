"""Cross-version tests through real Library HTTP and a Courses reader."""

from copy import deepcopy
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

from .test_graph import card, decide, propose, put
from .test_graph import lab as lab  # noqa: PLC0414 - pytest fixture re-export
from .test_isolation import USE, denied, resource, write


def test_two_editions_and_counterexample(lab, clients):
    p, cid, _, knowledge = lab
    k = knowledge("K1")
    decide(p, k)
    scene = {
        "fragmentId": "rest",
        "locator": {"unit": "ms", "start": 12000, "end": 18000},
        "classification": "open",
    }
    clip = {**resource(cid), "objectId": "V1", "format": "video", "fragments": [scene]}
    ref = put(p, clip)
    assert put(p, clip) == ref
    selected = {**ref, "fragmentId": "rest"}
    link = propose(p, selected, k, "demonstrate")
    decide(p, selected, linkId=link)
    placement = {
        "resource": selected,
        "knowledge": k,
        "format": "video",
        "role": "demonstrate",
        "purpose": "display",
        "language": "ru",
    }
    sixth = {"motion": deepcopy(placement)}
    ninth = {"review": deepcopy(placement)}
    assert propose(p, selected, k, "demonstrate") == link
    library = Library(p, None)
    assert library.inspect(sixth) == {"motion": True}
    counter = put(
        p,
        {
            **resource(cid),
            "objectId": "return",
            "asset": {
                "kind": "inline",
                "representation": "original",
                "text": "6 → 8 → 6 м за 0, 1, 2 с. Тело двигалось между совпадающими координатами.",
            },
        },
    )
    lid = propose(p, counter, k, "example")
    ninth["return"] = {
        **placement,
        "role": "example",
        "resource": counter,
        "format": "text",
    }
    assert library.inspect(ninth) == {"review": True, "return": False}
    decide(p, counter, linkId=lid)
    assert library.inspect(ninth) == {"review": True, "return": True}
    assert library.read(ninth["return"])["text"].startswith("6 → 8 → 6")
    rebuilt = deepcopy(ninth)
    rebuilt.pop("return")
    v2 = put(
        p,
        {
            **clip,
            "revision": 2,
            "fragments": [
                {**scene, "locator": {"unit": "ms", "start": 19000, "end": 25000}}
            ],
        },
    )
    updated = {**v2, "fragmentId": "rest"}
    rebuilt["review"]["resource"] = updated
    assert not library.inspect(rebuilt)["review"]
    decide(p, updated, linkId=propose(p, updated, k, "demonstrate"))
    assert library.inspect(rebuilt)["review"]
    assert sixth["motion"]["resource"] == ninth["review"]["resource"] == selected
    assert card(p, k, purpose="display")["item"]["ref"] == k
    write(
        p,
        "setGrant",
        {
            "collectionId": cid,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
            "ref": ref,
            "rights": [],
            "expectedPolicyRevision": 1,
        },
    )
    assert not library.inspect(sixth)["motion"]
    assert not library.inspect(ninth)["review"]
    assert library.inspect(rebuilt)["review"]
    assert library.inspect(ninth)["return"]


def test_suspend_nested_derivative(lab):
    p, cid, source, _ = lab
    mid = put(p, {**resource(cid), "objectId": "chapter", "dependencies": [source]})
    final = put(p, {**resource(cid), "objectId": "summary", "dependencies": [mid]})
    independent = put(p, {**resource(cid), "objectId": "other"})
    assert p.call("read", {**USE, "ref": final})["text"]
    decide(p, source, "suspend", "Пересмотр основания")
    denied(p.call, "read", {**USE, "ref": final})
    assert card(p, final, purpose="display")["status"] == "unavailable"
    assert p.call("read", {**USE, "ref": independent})["text"]
    decide(p, source)
    assert p.call("read", {**USE, "ref": final})["text"]


def test_late_evidence_watch(lab, clients, server, monkeypatch):
    p, cid, source, knowledge = lab
    k = knowledge("K1", draft=True)
    decide(p, source, linkId=propose(p, source, k, "evidence"))
    decide(p, k)
    explanation = put(p, {**resource(cid), "objectId": "chapter"})
    decide(p, explanation, linkId=propose(p, explanation, k, "explain"))
    placement = {
        "knowledge": k,
        "resource": explanation,
        "format": "text",
        "role": "explain",
        "purpose": "display",
        "language": "ru",
    }
    sub = uuid4().hex
    with psycopg.connect(server[1]["KNOWLEDGE_LIBRARY_DSN"]) as db:
        db.execute(
            "INSERT INTO subscriptions(id,app,tenant,principal,subject) VALUES(%s,%s,'school','product','same')",
            (sub, clients["Pid"]),
        )
    import os

    for key in server[1]:
        monkeypatch.setenv(key, os.getenv(key, ""))
    bootstrap("library-tests")
    learner = seed()["actors"]["learner"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        subscription.track(db, actor, sub, "unit", "citation", placement)
    assert subscription.reconcile(actor, p, sub) == 0
    reader = Library(p, None, subscription=sub)
    assert reader.read(placement)["text"]
    write(
        p,
        "setGrant",
        {
            "collectionId": cid,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
            "ref": source,
            "rights": ["discover"],
            "expectedPolicyRevision": 1,
        },
    )
    denied(p.call, "read", {**USE, "ref": k})
    with pytest.raises(Failure):
        reader.read(placement)
    assert subscription.catch_up(actor, p, sub) == 1
    with connect() as db:
        assert db.execute(
            "SELECT count(*),bool_and(stale) FROM learning_dependencies WHERE subscription=%s",
            (sub,),
        ).fetchone() == (3, True)


def test_two_private_shelves_and_revoked_chapter(lab, server, monkeypatch):
    """Real Library reads from two Courses training slots and a disjoint peer."""
    from contextlib import nullcontext

    from scripts.learning_lab.programs import programs
    from services.courses.learning import session, views, work
    from services.courses.storage import J, uid

    p, cid, source, knowledge = lab
    k = knowledge("K1")
    decide(p, k)
    chapter = put(p, {**resource(cid), "objectId": "chapter", "dependencies": [source]})
    decide(p, chapter, linkId=propose(p, chapter, k, "explain"))
    placement = {
        "knowledge": k,
        "resource": chapter,
        "format": "text",
        "role": "explain",
        "purpose": "display",
        "language": "ru",
        "assists": [],
    }
    for name, value in server[1].items():
        monkeypatch.setenv(name, value)
    bootstrap("library-tests")
    actors = seed()["actors"]
    learner = actors["learner"]
    with connect() as db, db.transaction(force_rollback=True):
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        peer = authorize(db, *actor.scope, actors["peer"]["subject_id"], 1)
        monkeypatch.setattr(views, "connect", lambda: nullcontext(db))
        monkeypatch.setattr(views, "gateway", lambda a: nullcontext(Library(p, None)))
        slots = []
        for course in ("physics-intro", "physics-9"):
            eid, edition = uid(), uid()
            manifest = programs()[course]
            manifest["placements"]["chapter"] = placement
            compiled = {
                "example": {
                    "placements": ["example-prompt", "chapter"],
                    "family": "example",
                }
            }
            db.execute(
                "INSERT INTO learning_editions VALUES(%s,%s,%s,%s,%s,'test',%s,%s,now())",
                (*actor.scope, edition, course, edition, J(manifest), J(compiled)),
            )
            db.execute(
                """INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,teacher,edition_id,stage,state)
               VALUES(%s,%s,%s,%s,%s,%s,'start','{}')""",
                (eid, *actor.owner, actors["teacher"]["subject_id"], edition),
            )
            current = work.owner(db, actor, eid)
            session.enter(
                db,
                actor,
                current,
                {"manifest": manifest, "compiled": compiled},
                "example",
                "Показ",
            )
            work.event(db, current, "test", {})
            e, ed, a, _ = session.context(db, actor, eid)
            session.show(db, actor, e, ed, a, "chapter")
            slots.append((eid, a["id"]))
            assert views.again(actor, a["id"], "chapter", 0)["content"] == "Движение"
            if course == "physics-intro":
                views.note(
                    db,
                    actor,
                    eid,
                    e["version"],
                    {
                        "placement": "chapter",
                        "position": 1,
                        "kind": "note",
                        "text": "Моя отметка",
                    },
                )
        own = {i["enrollmentId"]: i for i in views.shelf(db, actor)["items"]}
        assert own[slots[0][0]]["notes"][0]["text"] == "Моя отметка"
        assert not own[slots[1][0]]["notes"]
        assert "Моя отметка" not in str(views.shelf(db, peer))
        with pytest.raises(Failure):
            views.again(peer, slots[0][1], "chapter", 0)
        decide(p, source, "suspend", "Отзыв материала")
        for _, aid in slots:
            with pytest.raises(Failure):
                views.again(actor, aid, "chapter", 0)
        assert not p.call("search", {**USE, "query": "Моя отметка"})["total"]
