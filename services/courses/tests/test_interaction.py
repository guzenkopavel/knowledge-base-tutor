"""Uses the dedicated published pilot with a running worker."""

import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from ..contracts import check
from ..http.auth import hashed
from ..storage import connect, uid
from .client import PREFIX, Client

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_MV_TEST") != "1", reason="requires isolated courses + worker"
)


class Session:
    def __init__(self, monkeypatch, auto=False):
        self.secret = secrets.token_hex(32)
        monkeypatch.setenv("COURSES_VOICE_SECRET", self.secret)
        token = secrets.token_urlsafe(32)
        self.subject = uid()
        with connect() as db:
            db.execute(
                "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",
                (self.subject, ["learn", "review", "transfer"], hashed(token)),
            )
        self.login_token = token
        self.c = Client(token)
        self.eid = self.c.post(
            "/enrollments", {"course": "english-foundations", "edition": "1"}
        )["enrollmentId"]
        self.p = "/enrollments/" + self.eid
        self.l = self.p + "/lesson"
        self.c.post(self.p + "/actions", {"action": "start"}, self.wait()["version"])
        self.ack()
        self.state = self.c.get(self.l)
        check("LessonSession", self.state)
        if auto:
            self.mode("auto")
        self.call()

    def ack(self):
        v = self.wait()
        card = v["current"]
        self.c.post(
            self.p + "/deliveries/" + card["deliveryId"] + "/ack",
            {
                "attemptId": card["attemptId"],
                "digest": card["digest"],
                "status": "shown",
            },
            v["version"],
        )
        self.v = self.wait()["version"]

    def call(self):
        call = self.c.post(
            self.l + "/calls",
            {
                k: self.state[k]
                for k in ("lessonId", "scopeRev", "generation", "modeRev")
            },
            self.v,
        )
        check("CallTicket", call)
        self.cid = call["callId"]
        self.turn = uid()
        self.seq = 0
        self.ticket = call["ticket"]
        self.admit = self.event("open")

    def wait(self):
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            view = self.c.get(self.p)
            if not view["pendingOperation"]:
                return view
            time.sleep(0.35)
        raise TimeoutError()

    def mode(self, value):
        r = self.c.c.put(
            PREFIX + self.l + "/mode",
            json={"mode": value},
            headers={
                "If-Match": f'"{self.state["modeRev"]}"',
                "Idempotency-Key": uid(),
            },
        )
        assert r.status_code == 200, r.json()
        self.state.update(r.json())

    def event(self, kind, expected=200, **fields):
        data = {"type": "course.v1." + kind, "callId": self.cid}
        if kind == "open":
            data.update(ticket=self.ticket)
        else:
            self.seq += 1
            data.update(
                {k: self.admit[k] for k in ("generation", "scopeRev", "deliveryId")},
                turnId=self.turn,
                seq=self.seq,
                inputRev=0 if kind == "start" else 1,
            )
            if kind == "final":
                data.update(text="Tea", author="verified", end="complete")
        data.update(fields)
        r = self.c.c.post(
            "/internal/course-v1/turn-events",
            headers={"Authorization": "Bearer " + self.secret},
            json=data,
        )
        assert r.status_code == expected, (kind, r.status_code, r.json().get("code"))
        return r.json()


def progress(x):
    r = x.c.c.get(
        PREFIX + x.p + "/progress", headers={"X-Course-Protocol": "course.v2"}
    )
    assert r.status_code == 200
    return r.json()


def test_spoken_help_uses_current_delivery(monkeypatch):
    x = Session(monkeypatch)
    original = x.event("speak")["text"]
    for action, field in [
        ("hint", "hint"),
        ("repeat", "cue"),
        ("explain", "explanation"),
        ("repeat", "cue"),
    ]:
        x.c.post(x.p + "/actions", {"action": action}, x.v)
        view = x.wait()
        card = view["current"]
        x.c.post(
            x.p + "/deliveries/" + card["deliveryId"] + "/ack",
            {
                "attemptId": card["attemptId"],
                "digest": card["digest"],
                "status": "interrupted",
            },
            view["version"],
        )
        assert x.wait()["current"]["deliveryId"] != card["deliveryId"]
        x.ack()
        x.call()
        card = x.wait()["current"]
        assert card["assistance"] == "example"
        spoken = x.event("speak")["text"]
        assert spoken == card[field]
        if field == "cue":
            assert spoken == original != card["hint"]


@pytest.mark.parametrize("skip", [False, True])
def test_accepted_does_not_follow_to_next_attempt(monkeypatch, skip):
    x = Session(monkeypatch, True)
    x.event("start")
    speech = x.event("final", text="Could I get a cup of tea, please?")
    x.wait()
    accepted = progress(x)["accepted"]
    assert accepted["origin"] == "speech"
    assert accepted["operationId"] == speech["operationId"]
    x.c.post(x.p + "/actions", {"action": "next"}, x.wait()["version"])
    x.ack()
    assert "accepted" not in progress(x)
    assert x.c.get(x.l)["acceptedText"] is None
    aid = x.wait()["current"]["attemptId"]
    x.state = x.c.get(x.l)
    x.call()
    for text in ("Cancel, please.", "Pause please."):
        x.turn = uid()
        x.event("start")
        assert x.event("final", text=text)["intent"] == "ignore"
        assert x.wait()["version"] == x.v
    text = "Can I have two towels, please?"
    op = x.c.post(
        x.p + "/attempts/" + aid + "/submissions",
        {"action": "skip"} if skip else {"action": "answer", "text": text},
        x.v,
    )
    x.wait()
    x.c = Client(x.login_token)
    if skip:
        assert "accepted" not in progress(x)
        assert x.c.get(x.l)["acceptedText"] is None
    else:
        assert progress(x)["accepted"] == {
            "text": text,
            "origin": "typed",
            "attemptId": aid,
            "operationId": op["operationId"],
        }
        assert x.c.get(x.l)["acceptedText"] == text


def test_switch_recovery(monkeypatch):
    x = Session(monkeypatch)
    x.event("open", 403)
    assert x.event("start")["status"] == "accepted"
    x.mode("auto")
    assert x.event("final")["status"] == "review"
    assert x.event("partial", inputRev=2, text="late")["status"] == "duplicate"
    assert x.wait()["version"] == x.v
    key = uid()
    p = x.l + "/turns/" + x.turn
    assert x.c.get(p)["status"] == "review"
    body = {"inputRev": 1, "decision": "confirmAnswer", "edited": True, "text": "Tea"}

    def submit(_):
        return x.c.post(p + "/resolve", body, x.v, key)

    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(submit, range(2)))
    assert (
        replies[0]["operationId"]
        == replies[1]["operationId"]
        == x.c.get(p)["operationId"]
    )
    x.mode("review")
    x.c.post(p + "/resolve", dict(body, text="changed"), x.v, key, 409)
    assert (
        x.c.get("/operations/by-key/" + key)["operationId"] == replies[0]["operationId"]
    )
    assert x.wait()["feedback"]
    assert x.c.get(x.l)["acceptedText"] == "Tea"
    assert progress(x)["accepted"]["origin"] == "edited"
    with connect() as db:
        assert db.execute(
            "SELECT origin FROM input_turns WHERE turn_id=%s", (x.turn,)
        ).fetchone() == ("edited",)
        assert db.execute(
            "SELECT count(*) FROM verdicts WHERE eid=%s", (x.eid,)
        ).fetchone() == (1,)


def test_scope_and_claim(monkeypatch):
    x = Session(monkeypatch, True)
    x.event("start")
    x.mode("review")
    x.mode("auto")
    assert x.event("final")["status"] == "review"
    before = x.state["scopeRev"]
    x.state = x.c.post(
        x.l + "/settings", {"scopeRev": before, "scope": "personal"}, x.v
    )
    assert x.state["scopeRev"] != before and x.state["conversation"]
    x.event("lease", 403)
    x.c.post(x.l + "/settings", {"scopeRev": before, "scope": "role"}, x.v, status=412)
    x.call()
    x.event("start")
    assert x.event("final")["intent"] == "personal"
    assert x.wait()["version"] == x.v


def test_auto_and_dispute(monkeypatch):
    x = Session(monkeypatch, True)
    for expected, fields in [
        ("ignore", {"author": "echo"}),
        ("ignore", {"author": "unknown"}),
        ("repeat", {"text": "Повтори"}),
        ("explain", {"text": "Как сказать полотенце?"}),
        ("dispute", {"text": "Я сказал two, вы услышали one"}),
        ("clarify", {"text": "Can I have one towel, sorry, two towels, please?"}),
        ("answer", {"end": "uncertain"}),
        ("ignore", {"text": "Стоп"}),
        ("ignore", {"text": "Cancel, please."}),
        ("ignore", {"text": "Pause please."}),
    ]:
        x.turn = uid()
        x.event("start")
        r = x.event("final", **fields)
        assert (r["intent"], r["status"]) == (expected, "review")
    assert x.wait()["version"] == x.v
    x.turn = uid()
    x.event("start")
    text = "Could I get a cup of tea, please?"
    result = x.event("final", text=text)
    assert result["status"] == "accepted"
    x.mode("review")
    assert x.c.get(x.l + "/turns/" + x.turn)["operationId"] == result["operationId"]
    assert x.wait()["feedback"]["credit"] == ["polite-request"]
    assert x.c.get(x.l)["acceptedText"] == text


def test_authority_after_pause_and_foreign_scene(monkeypatch):
    x = Session(monkeypatch, True)
    x.event("start")
    x.c.post(x.p + "/actions", {"action": "pause"}, x.v)
    x.c.post(x.p + "/actions", {"action": "resume"}, x.wait()["version"])
    x.event("final", 403)
    v = x.wait()["version"]
    settings = {"scopeRev": x.state["scopeRev"], "scope": "role", "conversation": True}
    x.c.post(x.l + "/settings", {**settings, "sceneId": uid()}, v, status=403)
    old = x.state["sceneId"]
    y = x.c.post(x.l + "/settings", {**settings, "scene": "new"}, v)
    assert y["sceneId"] != old
    z = x.c.post(
        x.l + "/settings", {**settings, "sceneId": old, "scopeRev": y["scopeRev"]}, v
    )
    assert z["sceneId"] == old
    mentor = x.c.post(
        x.l + "/settings", {"scopeRev": z["scopeRev"], "agentId": "mentor"}, v
    )
    assert old not in {s["sceneId"] for s in mentor["scenes"]}
    x.c.post(
        x.l + "/settings",
        {**settings, "sceneId": old, "scopeRev": mentor["scopeRev"]},
        v,
        status=403,
    )


def test_delivery_fence(monkeypatch):
    x = Session(monkeypatch)
    spoken = x.event("speak")
    pid = uid()

    def report(i, **overrides):
        base = {
            "contentRev": spoken["contentRev"],
            "playbackId": pid,
            "sampleRate": 24000,
            "segment": i,
            "totalSamples": 1200,
            "playedSamples": 1200,
            "spanStart": 0,
            "spanEnd": 0,
            "complete": False,
        }
        return x.event("playback", **{**base, **overrides})["status"]

    assert report(1) == "stale"
    assert report(0) == "accepted"
    assert report(0) == "duplicate"
    assert report(2) == "stale"
    assert report(1, spanEnd=1, complete=True) == "stale"
    x.event("interrupted", playbackId=pid)
    assert report(1, spanEnd=len(spoken["text"]), complete=True) == "stale"
    with connect() as db:
        assert db.execute(
            "SELECT segment,complete FROM delivery_parts WHERE playback_id=%s", (pid,)
        ).fetchall() == [(0, False)]


def test_llm_failure_and_revoke_during_generation(monkeypatch):
    from services.courses.contracts import Failure
    from services.courses.interaction import messages

    x = Session(monkeypatch)
    s = x.c.post(
        x.l + "/settings",
        {"scopeRev": x.state["scopeRev"], "scope": "personal", "memory": False},
        x.v,
    )
    body = {"scopeRev": s["scopeRev"], "text": "Explain in English", "modality": "text"}
    k = uid()

    def unavailable(*args, authorize):
        authorize()
        raise Failure(503, "unavailable")

    monkeypatch.setattr(messages, "generate", unavailable)
    x.c.post(x.l + "/messages", body, x.v, k, 503)

    def changed(*args, authorize):
        authorize()
        x.c.post(
            x.l + "/settings", {"scopeRev": s["scopeRev"], "agentId": "mentor"}, x.v
        )
        return "response forbidden by revocation", None

    monkeypatch.setattr(messages, "generate", changed)
    x.c.post(x.l + "/messages", body, x.v, k, 412)
    assert x.wait()["version"] == x.v
    with connect() as db:
        assert db.execute(
            "SELECT ciphertext FROM lesson_messages WHERE eid=%s", (x.eid,)
        ).fetchall() == [(None,)]
        assert db.execute(
            "SELECT count(*) FROM memory_dispatch WHERE eid=%s", (x.eid,)
        ).fetchone() == (0,)


def test_new_turn_never_inherits_other_tab_auto(monkeypatch):
    x = Session(monkeypatch)
    x.mode("auto")
    x.event("start")
    assert x.event("final")["status"] == "review"
    assert x.wait()["version"] == x.v
    x.call()
    x.event("start")
    assert x.event("final", text="T")["status"] == "review"
    x.turn = uid()
    x.event("start")
    assert x.event("final", text="Tea.")["status"] == "accepted"
    assert x.wait()["feedback"]["criteria"] == {"polite-request": "retry"}


def test_controls_and_hint_dedup(monkeypatch):
    x = Session(monkeypatch)
    x.event("start")
    x.event("final", text="Stop")
    body = {"decision": "discard", "inputRev": 1}
    k = uid()
    path = x.l + "/turns/" + x.turn + "/resolve"
    assert (
        x.c.post(path, body, x.v, k)
        == x.c.post(path, body, x.v, k)
        == {"status": "discarded"}
    )
    x.c.post(path, dict(body, decision="personal"), x.v, k, 409)
    for action in ["hint", "repeat"]:
        x.c.post(x.p + "/actions", {"action": action}, x.v)
        x.ack()
    with connect() as db:
        assert db.execute(
            "SELECT count(*) FROM memory_dispatch WHERE eid=%s AND scene_id LIKE 'assessment-%%'",
            (x.eid,),
        ).fetchone() == (1,)


def test_help_policy_and_old_reply(monkeypatch):
    from services.courses.interaction import messages
    from services.courses.rules import reveals_fragment

    from .client import fixture

    hotel = fixture()["lessons"][1]["activities"][0]
    assert reveals_fragment(hotel, "Перевод — two towels")
    assert reveals_fragment(hotel, "Use 'Could I get' followed by a noun")
    assert not reveals_fragment(hotel, "Повтори вопрос медленнее.")
    x = Session(monkeypatch)
    s = x.c.post(
        x.l + "/settings",
        {"scopeRev": x.state["scopeRev"], "scope": "personal", "memory": False},
        x.v,
    )
    x.state = s
    x.call()
    def help_reply(*args, authorize):
        authorize()
        return "The word is tea", None
    monkeypatch.setattr(messages, "generate", help_reply)
    data = {"scopeRev": s["scopeRev"], "text": "Help", "modality": "text"}
    k = uid()
    r = x.c.post(x.l + "/messages", data, x.v, k)
    assert "tea" not in r["text"] and "подсказку" in r["text"]
    assert x.event("speak", deliveryId=r["messageId"])["text"] == r["text"]
    x.c.post(x.p + "/actions", {"action": "repeat"}, x.v)
    x.c.post(x.l + "/messages", data, x.v, k, 412)
    x.event("speak", 412, deliveryId=r["messageId"])


@pytest.mark.parametrize("finish", ["recording", "review", "accepted", "replace"])
def test_disconnect_preserves_only_finalized_turns(monkeypatch, finish):
    x = Session(monkeypatch, auto=finish == "accepted")
    path = x.l + "/turns/" + x.turn
    x.event("start")
    assert x.c.get(path)["status"] == "recording"
    if finish in ("review", "accepted"):
        decision = x.event("final", text="Could I get a cup of tea, please?")
        assert decision["status"] == finish
    if finish == "replace":
        x.call()
    else:
        x.event("closed")
        x.event("final", 403)
    receipt = x.c.get(path)
    if finish == "accepted":
        assert receipt["operationId"] == decision["operationId"]
    else:
        assert "operationId" not in receipt
    assert receipt["status"] == (
        finish if finish in ("review", "accepted") else "discarded"
    )


@pytest.mark.parametrize(
    "change",
    [{"agentId": "mentor"}, {"scene": "new", "scope": "role", "conversation": True}],
)
def test_switch_cannot_submit_an_unfinished_turn(monkeypatch, change):
    x = Session(monkeypatch, auto=True)
    x.event("start")
    x.c.post(x.l + "/settings", {"scopeRev": x.state["scopeRev"], **change}, x.v)
    x.event("final", 403)
    receipt = x.c.get(x.l + "/turns/" + x.turn)
    assert receipt["status"] == "discarded" and "operationId" not in receipt
