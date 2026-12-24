"""Dedicated local Reference DB, no external worker or real subjects."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest

from .. import lesson, worker
from ..contracts import check
from ..http.auth import hashed
from ..storage import connect, uid
from .client import PREFIX, Client, fixture
from .test_editions import ack, act, enroll, submissions

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FEEDBACK_TEST") != "1",
    reason="requires isolated published A1 and no worker",
)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")


def grade(assisted):
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES('a','demo',%s,'{learn,review}',%s)",
            (uid(), hashed(token)),
        )
    c = Client(token)
    p = enroll(c, fixture())
    act(c, p, "start")
    v = ack(c, p)
    if assisted:
        act(c, p, "hint")
        v = ack(c, p, "interrupted")
        act(c, p, "repeat")
        v = ack(c, p)
    l = c.get(p + "/lesson")
    receipt = c.post(
        submissions(p, v),
        {"action": "answer", "text": "Can I have tea, please?"},
        v["version"],
    )
    body = {
        "attemptId": v["current"]["attemptId"],
        "operationId": receipt["operationId"],
        "locale": "ru",
        "scopeRev": l["scopeRev"],
        "generation": l["generation"],
    }
    c.post(p + "/lesson/feedback-deliveries", body, c.get(p)["version"], status=412)
    assert worker.tick(lesson.apply)
    return c, p, body, token


@pytest.mark.parametrize("assisted", [True, False])
def test_closed_card(assisted):
    c, p, body, token = grade(assisted)
    path = p + "/lesson/feedback-deliveries"
    v = c.get(p)
    assert not v["current"]
    assert "operationId" not in c.get(p + "/progress")["attempts"][0]
    progress = c.c.get(
        PREFIX + p + "/progress", headers={"X-Course-Protocol": "course.v2"}
    ).json()
    assert progress["attempts"][0]["operationId"] == body["operationId"]
    assert progress["version"] == c.get(p)["version"]
    assert progress["accepted"] == {
        "operationId": body["operationId"],
        "attemptId": body["attemptId"],
        "text": "Can I have tea, please?",
        "origin": "typed",
    }
    keys = [uid(), uid()]

    def counts():
        with connect() as db:
            return [
                db.execute(
                    f"SELECT count(*) FROM {table} WHERE eid=%s", (v["enrollmentId"],)
                ).fetchone()[0]
                for table in ("verdicts", "operations", "memory_dispatch")
            ]

    before = counts()
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda k: c.post(path, body, v["version"], k), keys)
    check("FeedbackDelivery", a)
    assert a == b and a["nextAction"] == "next"
    assert ("образцом" if assisted else "самостоятельно") in " ".join(
        t["text"] for t in a["parts"]
    )
    assert c.post(path, body, v["version"], keys[0]) == a and v == c.get(p)
    c.post(path, dict(body, locale="en"), v["version"], keys[0], status=409)
    for k in ["attemptId", "operationId", "scopeRev", "generation"]:
        c.post(
            path,
            {**body, k: 99 if k == "generation" else uid()},
            v["version"],
            status=412,
        )
    other = Client(token)
    assert other.post(path, body, v["version"]) == a
    assert counts() == before
    c.post(
        p + "/reviews",
        {
            "attemptId": body["attemptId"],
            "revision": a["resultRev"],
            "reason": "Synthetic review",
        },
        v["version"],
    )
    c.post(path, body, v["version"], keys[0], status=412)
    assert worker.tick(lesson.apply)
    assert (
        "accepted"
        not in c.c.get(
            PREFIX + p + "/progress", headers={"X-Course-Protocol": "course.v2"}
        ).json()
    )
    assert c.get(p + "/lesson")["acceptedText"] is None
    c.post(path, body, c.get(p)["version"], status=412)
    with connect() as db:
        db.execute(
            "UPDATE accounts SET revoked=true WHERE login_hash=%s", (hashed(token),)
        )
    c.post(path, body, v["version"], keys[0], status=401)


def test_replay_during_another_task():
    c, p, body, _ = grade(False)
    path = p + "/lesson/feedback-deliveries"
    first = c.post(path, body, c.get(p)["version"])
    act(c, p, "next")
    v = ack(c, p)
    c.post(path, body, v["version"], status=412)
    body["scopeRev"] = c.get(p + "/lesson")["scopeRev"]
    replay = c.post(path, body, v["version"])
    assert replay == dict(first, nextAction="none")


def test_voice_scope_and_content_revision():
    from ..contracts import Failure
    from ..http.auth import resolve
    from ..interaction import session
    from ..interaction.delivery import deliver
    from ..storage import Store

    c, p, body, token = grade(False)
    v = c.get(p)
    result = c.post(p + "/lesson/feedback-deliveries", body, v["version"])
    event = {k: result[k] for k in ["deliveryId", "contentRev"]}

    def speak(client, data):
        with connect() as db:
            cookie = client.c.cookies["courses_session"]
            s = Store(db, resolve(db, cookie))
            e = s.load(v["enrollmentId"], lock=True)
            l = session(s, e)
            grant = {
                "session_hash": hashed(cookie),
                "protocol": "course.v2",
                "call_id": uid(),
            }
            return deliver(s, e, l, data, "speak", grant)

    allowed = speak(c, event)
    assert allowed["protected"] and allowed["parts"] == result["parts"]
    assert allowed["text"] == " ".join(part["text"] for part in result["parts"])
    with pytest.raises(Failure):
        speak(c, dict(event, contentRev="stale"))
    with pytest.raises(Failure):
        speak(Client(token), event)
    act(c, p, "next")
    with pytest.raises(Failure):
        speak(c, event)


@pytest.mark.parametrize("slots", [0, 1])
def test_v2_only_channel_and_tombstones(monkeypatch, slots):
    secret = secrets.token_hex(32)
    monkeypatch.setenv("COURSES_VOICE_SECRET", secret)
    c, p, b, _ = grade(False)
    l = p + "/lesson"
    v = c.get(p)["version"]
    monkeypatch.setenv("COURSES_MEDIA_CONNECTIONS", str(slots))
    with c.c as http:
        pool = getattr(http.app.state, "media", None)
        assert (pool is not None) == bool(slots)
        check_channel(c, l, b, v, secret, monkeypatch)
        if pool is not None:
            assert pool.get_stats()["requests_num"] > 5
    if pool is not None:
        assert pool.closed and not hasattr(c.c.app.state, "media")


def check_channel(c, l, b, v, secret, monkeypatch):
    capabilities = c.get(l + "/live-capabilities")
    check("LiveCapabilities", capabilities)
    assert capabilities["autoSpeak"] and "course.v2" in capabilities["protocols"]
    session = c.get(l)
    body = {k: session[k] for k in ("generation", "modeRev", "scopeRev", "lessonId")}
    body["protocol"] = "course.v2"
    key = uid()
    call = c.post(l + "/live-calls", body, v, key)
    assert call == c.post(l + "/live-calls", body, v, key) and call["url"].endswith(
        "/course.v2"
    )

    def send(kind, seq=None, protocol="v2", status=200, **fields):
        data = {"type": f"course.{protocol}." + kind, "callId": call["callId"]}
        if seq:
            data.update(seq=seq, generation=b["generation"], scopeRev=b["scopeRev"])
        reply = c.c.post(
            f"/internal/course-{protocol}/turn-events",
            headers={"Authorization": "Bearer " + secret},
            json={**data, **fields},
        )
        assert reply.status_code == status
        return reply.json().get("status")

    send("open", protocol="v1", ticket=call["ticket"], status=403)
    assert send("open", ticket=call["ticket"]) == "accepted"
    send("open", ticket=call["ticket"], status=403)
    result = c.post(l + "/feedback-deliveries", b, v)
    req = {
        "requestId": uid(),
        "playbackId": uid(),
        "contentRev": result["contentRev"],
        "deliveryId": result["deliveryId"],
    }
    assert send("interrupted", 2, **req) == "accepted"
    assert send("speak", 1, **req) == "duplicate"
    req.update(requestId=uid(), playbackId=uid())
    assert send("speak", 1, **req) == "accepted"
    assert send("speak", 1, **req) == "duplicate"
    assert send("speak", 2, **dict(req, playbackId=uid())) == "stale"
    assert send("speak", 3, **req) == "accepted"
    lease = {"turnId": uid(), "deliveryId": session["lessonId"], "inputRev": 0}
    assert send("lease", 2, **lease) == "stale"
    assert send("lease", 1, **lease) == "accepted"
    assert send("lease", 1, **lease) == "duplicate"
    cursor = dict(
        req,
        segment=0,
        playedSamples=10,
        totalSamples=20,
        sampleRate=24000,
        spanStart=0,
        spanEnd=0,
        complete=False,
    )
    assert send("playback", 2, **cursor) == "accepted"
    assert send("playback", 2, **cursor) == "duplicate"
    assert send("interrupted", 4, **req) == "accepted"
    assert send("playback", 5, **dict(cursor, playedSamples=19)) == "duplicate"
    assert send("speak", 6, **req) == "duplicate"
    assert send("speak", 1, **dict(req, requestId=uid())) == "stale"
    req.update(requestId=uid(), playbackId=uid())
    assert send("speak", 1, **req) == "accepted"
    assert send("playback", 2, **dict(cursor, **req, segment=1)) == "stale"
    assert send("speak", 3, **req) == "duplicate"
    c.post(l + "/live-calls", body, v)
    send("speak", 4, status=403, **req)
    c.post(l + "/live-calls", body, v, key, status=412)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "0")
    assert c.get(l + "/live-capabilities") == {
        "protocols": ["course.v1"],
        "wait": False,
        "autoSpeak": False,
        "feedback": False,
    }
    c.post(l + "/live-calls", body, v, status=404)
    c.post(l + "/feedback-deliveries", b, v, status=404)
    body.pop("protocol")
    assert c.post(l + "/calls", body, v)["url"].endswith("/course.v1")


@pytest.mark.parametrize("outcome", ["stop", "revoke", "timeout", "own", "change"])
def test_protected_recheck_unlocked(monkeypatch, outcome):
    from threading import Event

    from services.courses.companion_client import CompanionError
    from services.courses.interaction import delivery

    from ..interaction.dispatch import seal
    from ..storage import J, digest

    secret = secrets.token_hex(32)
    monkeypatch.setenv("COURSES_VOICE_SECRET", secret)
    c, p, _, _ = grade(False)
    l = p + "/lesson"
    v = c.get(p)
    state = c.get(l)
    state = c.post(
        l + "/settings",
        {"scope": "personal", "scopeRev": state["scopeRev"]},
        v["version"],
    )
    body = {k: state[k] for k in ("generation", "modeRev", "scopeRev", "lessonId")}
    call = c.post(l + "/live-calls", dict(body, protocol="course.v2"), v["version"])
    mid = uid()
    text = "A test."
    with connect() as db:
        db.execute(
            """INSERT INTO lesson_messages(app_id,tenant_id,subject_id,eid,message_id,session_hash,key_hash,fingerprint,scope_rev,
                generation,content_digest,ciphertext,packet_id,shown_at)
                SELECT app_id,tenant_id,subject_id,eid,%s,session_hash,%s,%s,scope_rev,generation,%s,%s,'old',now()
                FROM call_grants WHERE call_id=%s""",
            (
                mid,
                uid(),
                uid(),
                digest(text),
                seal(
                    "a",
                    mid,
                    {
                        "version": v["version"],
                        "text": text,
                        "basis": delivery.basis({}),
                    },
                ),
                call["callId"],
            ),
        )
        db.execute(
            """INSERT INTO memory_dispatch(app_id,tenant_id,subject_id,eid,source_id,purpose,agent_id,lesson_id,actor_rev,state,remote_receipt)
            SELECT app_id,tenant_id,subject_id,eid,%s,'test',agent_id,lesson_id,1,'committed',%s FROM lesson_sessions WHERE eid=%s""",
            (mid, J({"id": "own", "rev": 1}), v["enrollmentId"]),
        )
    path = "/internal/course-v2/turn-events"

    def post(kind, **fields):
        response = c.c.post(
            path,
            headers={"Authorization": "Bearer " + secret},
            json={"type": "course.v2." + kind, "callId": call["callId"], **fields},
        )
        assert response.status_code == 200
        return response.json()

    entered, release = Event(), Event()

    class Check:
        @staticmethod
        def valid(packet):
            entered.set()
            assert release.wait(timeout=5)
            if outcome == "timeout":
                raise CompanionError()
            return packet == "fresh" or outcome in ("stop", "revoke")

        @staticmethod
        def context(*args, **kwargs):
            return {
                "packet_id": "fresh",
                "history": [{"source": {"id": "own", "rev": 1}, "role": "agent"}],
                "facts": [{"id": "changed"}] if outcome == "change" else [],
            }

    monkeypatch.setattr(delivery, "contact", lambda *args: Check())
    post("open", ticket=call["ticket"])
    req = {
        "generation": state["generation"],
        "scopeRev": state["scopeRev"],
        "deliveryId": mid,
        "contentRev": digest(text),
        "requestId": uid(),
        "playbackId": uid(),
    }
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(post, "speak", seq=1, **req)
        try:
            assert entered.wait(timeout=2), worker.result()
            with connect() as db:
                db.execute(
                    "SELECT 1 FROM enrollments WHERE eid=%s FOR UPDATE NOWAIT",
                    (v["enrollmentId"],),
                )
                if outcome == "revoke":
                    db.execute(
                        "UPDATE call_grants SET revoked=true WHERE call_id=%s",
                        (call["callId"],),
                    )
            if outcome == "stop":
                assert post("interrupted", seq=2, **req)["status"] == "accepted"
        finally:
            release.set()
        result = worker.result()
        if outcome == "own":
            assert result["status"] == "accepted" and result["text"] == text
        else:
            assert result == {"status": "stale"}
