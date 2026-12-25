"""Real pinned DeepTutor in a separate local process; no external provider."""

import json
import os

import psycopg
import pytest

from scripts.learning_lab.fixtures import seed
from services.knowledge_library import worker
from services.knowledge_library.deeptutor import (
    PIN,
    POLICY,
    AuthoringError,
    Input,
    parse,
)

from .test_budget import GRANTS, audit, configure, job, status
from .test_isolation import RIGHTS, USE, denied, resource, scope, write

pytestmark = pytest.mark.skipif(
    os.getenv("LEARNING_LAB_TEST") != "1",
    reason="requires isolated local DeepTutor installation",
)


def ref(name):
    return {"collectionId": "lab", "objectId": name, "revision": 1}


def test_pinned_book_mark_and_retrieval(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVATE_TEST_TOKEN", "must-not-be-forwarded")
    case = seed()["cases"]["A-17"]
    source = Input(
        ref("A-17"),
        ("# Условие\n\n" + case + "\n\nЛишний раздел").encode(),
        query="планшете",
    )
    quiz = {
        "type": "quiz",
        "id": "local",
        "status": "ready",
        "payload": {
            "questions": [
                {
                    "question": "Каков путь?",
                    "correct_answer": "10 м",
                    "explanation": "Закрытый разбор",
                }
            ]
        },
    }
    animation = {
        "type": "animation",
        "id": "visual",
        "status": "ready",
        "payload": {
            "description": "Координата не меняется",
            "html": "<script>secret</script>",
        },
    }
    video = {
        "material": {
            "metadata": {"duration_seconds": 22},
            "transcript": {
                "cues": [
                    {"start": 12, "end": 18, "text": "Остановка тележки"},
                    {"start": 20, "end": 22, "text": "Чужой фрагмент"},
                ]
            },
        },
        "startMs": 12000,
        "endMs": 18000,
    }
    result = parse(
        [
            source,
            Input(ref("book"), json.dumps([quiz, animation]).encode(), "book"),
            Input(ref("book2"), json.dumps([quiz]).encode(), "book"),
            Input(ref("video"), json.dumps(video).encode(), "mark"),
        ],
        temp_parent=tmp_path,
    )
    assert len(result) == 5
    assert result[0]["text"] == case and result[0]["locator"]["start"] == 11
    assert result[1]["text"] == "Q1: Каков путь?"
    assert result[1]["fragmentId"] != result[3]["fragmentId"]
    assert result[2]["representation"] == "description"
    assert result[4]["locator"] == {"unit": "ms", "start": 12000, "end": 18000}
    assert result[4]["text"] == "Остановка тележки"
    assert all(PIN in item["origin"] for item in result)
    for private in (
        "10 м",
        "Закрытый разбор",
        "Чужой фрагмент",
        "secret",
        "Лишний раздел",
    ):
        assert private not in str(result)
    assert not list(tmp_path.iterdir())
    # No stale inventory, index or cache after withdrawing the previous source.
    assert (
        parse(
            [Input(ref("other"), b"Other material", query="планшете")],
            temp_parent=tmp_path,
        )
        == []
    )
    with pytest.raises(AuthoringError):
        parse([Input(ref("broken"), b"invalid", "book")], temp_parent=tmp_path)
    assert not list(tmp_path.iterdir())


def test_sandbox_and_cleanup(tmp_path, monkeypatch):
    from services.knowledge_library import deeptutor

    original = deeptutor._sandbox
    sibling = tmp_path / "private"
    sibling.write_text("forbidden")

    def with_probe(home, python, source):
        args = original(home, python, source)
        bridge = home / "bridge.py"
        probe = f"""
from pathlib import Path
import socket
try:
    Path({str(sibling)!r}).read_text()
except PermissionError:
    pass
else:
    raise RuntimeError("private file was visible")
try:
    socket.socket().bind(("127.0.0.1",0))
except PermissionError:
    pass
else:
    raise RuntimeError("network permitted")
"""
        bridge.write_text(probe + bridge.read_text())
        return args

    monkeypatch.setattr(deeptutor, "_sandbox", with_probe)
    doc = Input(ref("source"), b"only allowed content")
    assert parse([doc], temp_parent=tmp_path)[0]["text"] == "only allowed content"
    with pytest.raises(AuthoringError):
        parse([doc], temp_parent=tmp_path, timeout=0.001)
    assert list(tmp_path.iterdir()) == [sibling]


@pytest.fixture
def authoring(server, clients):
    p = clients["P"]
    dsn = server[1]["KNOWLEDGE_LIBRARY_DSN"]
    cid = scope(clients, "shared", GRANTS)
    configure(p, "author")
    doc = {**resource(cid), "rights": [*RIGHTS, "model"]}
    request = {
        "collectionId": cid,
        "role": "explain",
        "purpose": "display",
        "format": "text",
        "language": "ru",
        "depth": "intro",
        "policy": POLICY,
        "budgetId": "author",
        "signal": "request",
        "task": "extract",
    }
    return p, dsn, doc, request


def test_actual_worker_and_selected_source(authoring):
    p, dsn, doc, request = authoring
    text = json.dumps(seed()["motion"]["F1"])
    full = text + " Закрытое решение"
    parts = [
        {
            "fragmentId": "prompt",
            "classification": "prompt",
            "locator": {"unit": "char", "start": 0, "end": len(text)},
        },
        {
            "fragmentId": "answer",
            "classification": "key",
            "locator": {"unit": "char", "start": len(text), "end": len(full)},
        },
    ]
    source = write(
        p,
        "importRevision",
        {**doc, "asset": {**doc["asset"], "text": full}, "fragments": parts},
    )["ref"]
    denied(write, p, "enrich", {**request, "inputs": [source]})
    selected = {**source, "fragmentId": "prompt"}
    operation = write(p, "enrich", {**request, "inputs": [selected]})
    assert worker.tick(dsn=dsn, work_id=job(operation))
    draft = status(p, operation)
    assert draft["state"] == "review"
    assert draft["cost"]["chargedMicros"] == 0
    denied(p.call, "read", {**USE, "ref": draft["ref"]})
    review = {**USE, "purpose": "review"}
    assert p.call("read", {**review, "ref": draft["ref"]})["text"] == text
    card = p.call("resolve", {**review, "refs": [draft["ref"]]})["items"][0]
    assert card["origin"].startswith("deeptutor:" + PIN)
    assert card["dependencies"] == [selected]
    with psycopg.connect(dsn) as db:
        candidate = db.execute(
            "SELECT candidate FROM library_work WHERE id=%s", (job(operation),)
        ).fetchone()[0]
    assert candidate["sources"][0]["ref"] == selected
    assert "Закрытое" not in str(candidate)


def test_stale_after_real_parse(authoring, clients):
    p, dsn, doc, request = authoring
    doc = {**doc, "objectId": "A2", "title": "Скрывать заголовок и превью"}
    original = write(p, "importRevision", doc)["ref"]
    independent = [
        write(p, "importRevision", {**doc, "objectId": oid, "title": oid})["ref"]
        for oid in ("A1", "A3")
    ]
    operation = write(
        p,
        "enrich",
        {**request, "inputs": [original], "task": "translate", "language": "en"},
    )
    provider = worker.SyntheticProvider(dsn, text="Controlled translation")
    lease = worker.claim(dsn, provider, work_id=job(operation))
    assert worker.start_dispatch(dsn, lease)
    receipt = provider.send(lease["provider_key"], lease["request"], lease["reserved"])
    assert PIN in receipt.candidate["origin"] and receipt.candidate["sources"]
    replacement = write(
        p, "importRevision", {**doc, "revision": 2, "title": "Новые правила заголовков"}
    )["ref"]
    write(
        p,
        "setGrant",
        {
            "collectionId": request["collectionId"],
            "expectedPolicyRevision": 1,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
            "ref": original,
            "rights": [],
        },
    )
    worker.settle(dsn, lease, receipt)
    worker.attach(dsn, lease)
    assert audit(dsn, job(operation)) == (
        "stale",
        0,
        100,
        lease["provider_key"],
        None,
        1,
    )
    denied(status, p, operation)
    for ref in (*independent, replacement):
        assert p.call("read", {**USE, "ref": ref})["text"]
    assert not p.call("resolve", {**USE, "refs": [replacement]})["items"][0][
        "relations"
    ]


def test_controlled_translation_needs_editor(authoring):
    p, dsn, doc, request = authoring
    condition = "В чужой сессии нельзя показывать содержимое и превью."
    source = write(
        p, "importRevision", {**doc, "asset": {**doc["asset"], "text": condition}}
    )["ref"]
    translation = {**request, "inputs": [source], "language": "en", "task": "translate"}

    def generate(answer):
        operation = write(p, "enrich", translation)
        assert worker.tick(
            worker.SyntheticProvider(dsn, text=answer), dsn=dsn, work_id=job(operation)
        )
        draft = status(p, operation)
        assert draft["state"] == "review"
        assert (
            p.call("read", {**USE, "ref": draft["ref"], "purpose": "review"})["text"]
            == answer
        )
        return draft

    partial = generate("Hide the contents in other sessions.")
    write(
        p,
        "review",
        {
            "ref": partial["ref"],
            "linkId": partial["linkId"],
            "action": "reject",
            "reason": "Потеряно ограничение на превью",
            "purpose": "display",
        },
    )
    denied(p.call, "read", {**USE, "ref": partial["ref"]})
    assert p.call("read", {**USE, "ref": source})["text"] == condition
    complete = generate("Hide contents and previews in other sessions.")
    write(
        p,
        "review",
        {
            "ref": complete["ref"],
            "linkId": complete["linkId"],
            "action": "approve",
            "reason": "Оба ограничения сохранены",
            "purpose": "display",
        },
    )
    assert status(p, complete)["state"] == "confirmed"
    assert "previews" in p.call("read", {**USE, "ref": complete["ref"]})["text"]
    assert job(write(p, "enrich", translation)) == job(complete)
