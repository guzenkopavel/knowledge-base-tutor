"""Learning dictation acceptance. Use the dedicated, idle voice-tests database."""

import hashlib
import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx
import pytest
from psycopg.types.json import Jsonb
from websockets.sync.client import connect as websocket

from scripts.learning_lab import library, programs
from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.voice import configure
from services.courses.http.auth import hashed
from services.courses.lesson import apply
from services.courses.storage import connect, uid
from services.courses.worker import tick

from .client import Client


@pytest.fixture(scope="module")
def lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Requires dedicated Docker lab")
    env = os.environ.copy()
    try:
        os.environ.update(configure(bootstrap("voice-tests"), 19662))
        os.environ.update(
            COURSES_ORIGIN="http://127.0.0.1:19650",
            COURSES_LEARNING="1",
            COURSES_DB_TIMEOUT="20",
            LIBRARY_URL="http://127.0.0.1:19651",
            COURSES_ENGINE="reference",
            COURSES_ROUTES="reference",
            COURSES_LLM_PROVIDER="ollama",
        )
        library.provision(os.environ)
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "services.knowledge_library.http:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                "19651",
                "--no-access-log",
            ]
        )
        try:
            for _ in range(120):
                assert server.poll() is None
                try:
                    httpx.get(os.environ["LIBRARY_URL"], trust_env=False)
                    break
                except httpx.ConnectError:
                    time.sleep(0.25)
            else:
                raise TimeoutError
            docs = [
                d
                for d in programs.materials()
                if d["objectId"] in {"topic-K", "source-K", "K1", "start-ruler"}
            ]
            m = programs.programs()["physics-intro"]
            placements = {"diagnostic-prompt": m["placements"]["diagnostic-prompt"]}
            with library.client(os.environ, "editor") as editor:
                library.install(editor, [{"placements": placements}], docs)
            yield Path(os.environ["COURSES_HOME"])
        finally:
            server.terminate()
            server.wait(timeout=20)
    finally:
        os.environ.clear()
        os.environ.update(env)


@pytest.fixture
def lesson(lab):
    actor = seed()["actors"]["learner"]
    eid, aid = uid(), uid()
    with connect() as db:
        manifest = programs.programs()["physics-intro"]
        db.execute(
            """INSERT INTO learning_editions(app_id,tenant_id,id,course,edition,digest,manifest,compiled)
            VALUES(%s,%s,'voice-fixture','physics-intro','voice-fixture','fixture',%s,%s) ON CONFLICT DO NOTHING""",
            (
                actor["app_id"],
                actor["tenant_id"],
                Jsonb(manifest),
                Jsonb({"diagnostic": {"placements": ["diagnostic-prompt"]}}),
            ),
        )
        db.execute(
            """INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,teacher,edition_id,stage,state)
          VALUES(%s,%s,%s,%s,'teacher','voice-fixture','answer',%s)""",
            (
                eid,
                actor["app_id"],
                actor["tenant_id"],
                actor["subject_id"],
                Jsonb(
                    {
                        "attempt": aid,
                        "step": "diagnostic",
                        "prompt": "diagnostic-prompt",
                    }
                ),
            ),
        )
        db.execute(
            """INSERT INTO learning_attempts(id,enrollment,step,variant,variant_revision,family,mode,subject_type,evaluation_ref,criteria,context)
            VALUES(%s,%s,'observe','fresh',1,'fresh','diagnostic','motion.v1','item','{}','{}')""",
            (aid, eid),
        )
    client = Client((lab / "learner").read_text()).c
    client.app.state.learning_actors = {
        (actor["app_id"], actor["tenant_id"], actor["subject_id"])
    }
    path = f"/v2/courses/enrollments/{eid}/voice"
    body = {"generation": 1, "attemptId": aid, "consent": True}
    headers = {"If-Match": '"0"', "Idempotency-Key": uid()}
    return client, path, body, headers


def test_access_and_review(lab, lesson, monkeypatch):
    c, path, body, headers = lesson
    for key in ("peer", "foreign", "other_tenant"):
        stranger = Client((lab / key).read_text()).c
        assert stranger.get(path).status_code == 404
        assert stranger.post(path, headers=headers, json=body).status_code == 404
    for name in ("Origin", "X-CSRF-Token"):
        assert (
            c.post(path, headers={**headers, name: "bad"}, json=body).status_code == 403
        )
    assert (
        c.post(path, headers=headers, json={**body, "consent": False}).status_code
        == 422
    )
    assert (
        c.post(path, headers=headers, json={**body, "generation": 2}).status_code == 409
    )
    call = c.post(path, headers=headers, json=body).json()
    assert c.post(path, headers=headers, json=body).json() == call
    cid = call["callId"]
    target = "/internal/course-v1/turn-events"
    opening = {"type": "course.v1.open", "ticket": call["ticket"], "callId": cid}
    assert c.post(target, json=opening).status_code == 403

    def send(event):
        return c.post(
            target,
            json=event,
            headers={"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]},
        )

    assert send({**opening, "ticket": "wrong"}).status_code == 403
    assert send(opening).status_code == 200
    assert send(opening).status_code == 403
    envelope = {
        "callId": cid,
        "scopeRev": cid,
        "deliveryId": body["attemptId"],
        "generation": 1,
        "turnId": uid(),
    }
    start = {**envelope, "type": "course.v1.start", "seq": 1, "inputRev": 0}
    assert send({**start, "seq": 2}).status_code == 409
    assert send(start).status_code == 200
    final = {
        **envelope,
        "type": "course.v1.final",
        "seq": 2,
        "inputRev": 1,
        "author": "verified",
        "end": "uncertain",
        "text": "две секунды",
    }
    assert send({**final, "generation": 2}).status_code == 409
    result = send(final).json()
    assert (
        result["status"] == "review"
        and result["intent"] == "clarify"
        and "operationId" not in result
    )
    assert send(final).status_code == 409
    assert c.get(path).json()["draft"]["text"] == final["text"]
    assert send({**start, "seq": 3, "type": "course.v1.speak"}).status_code == 403
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    assert send({**start, "seq": 3}).status_code == 409
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    with connect() as db:
        db.execute(
            "UPDATE learning_enrollments SET version=1 WHERE state->>'attempt'=%s",
            (body["attemptId"],),
        )
        assert (
            db.execute(
                "SELECT count(*) FROM learning_submissions WHERE attempt=%s",
                (body["attemptId"],),
            ).fetchone()[0]
            == 0
        )
    assert send({**start, "seq": 3}).status_code == 409
    assert not c.get(path).json()["draft"]


def recording():
    manifest = json.loads(Path("projects/voice-demo/phrases/tatiana.json").read_text())
    phrase = next(p for p in manifest["phrases"] if p["id"] == "c09-ru")
    clip = next(
        r
        for r in phrase["recordings"]
        if r["status"] == "approved" and r["sampleRate"] == 24000
    )
    path = Path("projects/voice-clips") / clip["file"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == clip["sha256"]
    with wave.open(str(path), "rb") as data:
        assert (data.getframerate(), data.getnchannels(), data.getsampwidth()) == (
            24000,
            1,
            2,
        )
        return data.readframes(data.getnframes())


def dictate(call):
    with websocket(call["url"], origin=os.environ["COURSES_ORIGIN"], proxy=None) as ws:
        ws.send(
            json.dumps(
                {
                    "type": "course.v1.open",
                    "callId": call["callId"],
                    "ticket": call["ticket"],
                }
            )
        )
        assert json.loads(ws.recv(timeout=30))["type"] == "course.v1.ready"
        source = bytes(24000) + recording() + bytes(240000)
        start = time.monotonic()
        for offset in range(0, len(source), 1920):
            ws.send(source[offset : offset + 1920])
            time.sleep(max(0, start + (offset + 1920) / 48000 - time.monotonic()))
        while True:
            event = json.loads(ws.recv(timeout=25))
            assert event["type"] != "course.v1.error", event["code"]
            if event["type"] == "course.v1.final":
                assert event["decision"]["status"] == "review"
                assert "спасибо" in event["text"].lower(), event["text"]
                return event


def a1(lab):
    token = uid()
    with connect() as db:
        db.execute(
            """INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES('a','demo',%s,'{learn}',%s)""",
            (uid(), hashed(token)),
        )
    client = Client(token)
    enrollment = client.post(
        "/enrollments", {"course": "english-foundations", "edition": "1"}
    )
    path = "/enrollments/" + enrollment["enrollmentId"]

    def view():
        for _ in range(8):
            state = client.get(path)
            if not state["pendingOperation"]:
                return state
            tick(apply)
        raise TimeoutError

    client.post(path + "/actions", {"action": "start"}, view()["version"])
    state = view()
    card = state["current"]
    client.post(
        path + "/deliveries/" + card["deliveryId"] + "/ack",
        {"attemptId": card["attemptId"], "digest": card["digest"], "status": "shown"},
        state["version"],
    )
    session = client.get(path + "/lesson")
    call = client.post(
        path + "/lesson/calls",
        {k: session[k] for k in ("lessonId", "scopeRev", "generation", "modeRev")},
        view()["version"],
    )
    event = dictate(call)
    assert view()["current"]["attemptId"] == card["attemptId"]
    print("A1 review", event["text"])


@pytest.mark.skipif(
    os.getenv("LEARNING_LIVE_VOICE") != "1",
    reason="Requires dedicated Voice API and STT",
)
def test_live_voice(lab, lesson):
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "services.courses.http:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            "19650",
            "--no-access-log",
        ]
    )
    try:
        for _ in range(120):
            assert server.poll() is None
            try:
                if httpx.get(
                    os.environ["COURSES_ORIGIN"] + "/health/ready", trust_env=False
                ).is_success:
                    break
            except httpx.ConnectError:
                time.sleep(0.25)
        else:
            raise TimeoutError
        c, path, body, headers = lesson
        call = c.post(path, json=body, headers=headers).json()
        event = dictate(call)
        assert c.get(path).json()["draft"]["text"] == event["text"]
        print("Learning review", event["text"])
        a1(lab)
    finally:
        server.terminate()
        server.wait(timeout=20)
