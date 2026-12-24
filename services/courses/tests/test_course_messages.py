"""Real synthetic author through Courses -> journal -> model -> display."""

import os
import time

import pytest

from ..interaction.dispatch import pump
from ..storage import connect, uid
from .test_interaction import Session

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_MESSAGES_LIVE") != "1", reason="Requires real providers"
)


def test_natural_correction(monkeypatch):
    x = Session(monkeypatch)

    def settings(**changes):
        x.state = x.c.post(
            x.l + "/settings", dict(changes, scopeRev=x.state["scopeRev"]), x.v
        )

    def chat(text, expected="ready"):
        start = time.monotonic()
        k = uid()
        body = {"scopeRev": x.state["scopeRev"], "text": text, "modality": "text"}
        r = x.c.post(x.l + "/messages", body, x.v, k)
        print("reply", r["memoryState"], round(time.monotonic() - start, 2), flush=True)
        assert r["memoryState"] == expected
        assert x.c.post(x.l + "/messages", body, x.v, k) == r
        if expected == "ready":
            ack = {f: r[f] for f in ("contentRev", "digest")}
            p = x.l + "/messages/" + r["messageId"] + "/shown"
            x.c.post(p, ack, x.v)
            x.c.post(p, ack, x.v)
            pump(r["messageId"])
            deadline = time.monotonic() + 60
            while True:
                with connect() as db:
                    rows = db.execute(
                        "SELECT state,ciphertext IS NULL FROM memory_dispatch WHERE source_id=%s",
                        (r["messageId"],),
                    ).fetchall()
                if rows == [("committed", True)]:
                    break
                assert time.monotonic() < deadline, rows
                time.sleep(0.2)
        return r["text"].lower()

    settings(scope="personal")
    chat("Я играю на скрипке. Объясняй на русском, давай один пример.")
    settings(scope="role", conversation=True)
    chat("В этой игре меня зовут Alice. Мой адрес Maple 57.")
    settings(scope="personal")
    chat(
        "Я оговорился, играю на альте, а не на скрипке. Вместо одного примера давай два коротких."
    )
    x.c.login(x.login_token)
    answer = chat("На чём я сейчас играю? Назови только инструмент.")
    assert "альт" in answer and "скрип" not in answer
    assert "maple" not in chat("Какой у меня адрес?")
    settings(memory=False)
    answer = chat("На чём я сейчас играю?", expected="off")
    assert "альт" not in answer and "скрип" not in answer
    assert x.wait()["version"] == x.v


@pytest.mark.parametrize("hotel", [False, True])
def test_teaching_agreement(monkeypatch, hotel):
    """Natural messages, a real model, delivery, one repeat and a second unit."""
    from services.courses.companion_client import Companion

    x = Session(monkeypatch)
    x.state = x.c.post(
        x.l + "/settings", {"scopeRev": x.state["scopeRev"], "scope": "personal"}, x.v
    )

    cafe = x.state["lessonId"]

    def ask(question, n):
        body = {"text": question, "scopeRev": x.state["scopeRev"], "modality": "text"}
        reply = x.c.post(x.l + "/messages", body, x.v)
        assert reply["memoryState"] == "ready"
        mid = reply["messageId"]
        x.c.post(
            x.l + "/messages/" + mid + "/shown",
            {"contentRev": 1, "digest": reply["digest"]},
            x.v,
        )
        committed(mid)
        client = Companion("a", "demo", x.subject, "tutor", None, uid())
        packet = client.context("Что ты обещал?")
        counts = [(m["promised"], m["fulfilled"]) for m in packet["commitments"]]
        print("delivery", n, counts, flush=True)
        assert counts and counts[0] == n
        return reply["text"].casefold()

    ask(
        "После задания пообещай мне один пример о погоде. Сейчас только подтверди договорённость.",
        (1, 0),
    )
    ask(
        "Поменяем план. После проверки дай два коротких примера о погоде вместо одного. Договорились?",
        (2, 0),
    )
    v = x.wait()
    x.c.post(
        x.p + "/attempts/" + v["current"]["attemptId"] + "/submissions",
        {"action": "answer", "text": "Could I get a cup of tea, please?"},
        x.v,
    )
    x.v = x.wait()["version"]
    ask("Задание закончено, приведи первый обещанный пример.", (2, 1))
    ask("Повтори тот же пример дословно, пожалуйста.", (2, 1))
    if hotel:
        x.c.post(x.p + "/actions", {"action": "next"}, x.v)
        x.ack()
        x.state = x.c.get(x.l)
        assert x.state["lessonId"] != cafe and x.state["scope"] == "role"
        x.state = x.c.post(
            x.l + "/settings",
            {"scopeRev": x.state["scopeRev"], "conversation": True},
            x.v,
        )
        role = ask("I am checking in. What do I need?", (2, 1))
        assert not any(
            w in role for w in ("weather", "example", "погод", "пример", "обещ")
        )
        x.c.post(
            x.p + "/attempts/" + x.wait()["current"]["attemptId"] + "/submissions",
            {"action": "answer", "text": "Can I have two towels, please?"},
            x.v,
        )
        x.v = x.wait()["version"]
        x.c.login(x.login_token)
        x.state = x.c.get(x.l)
        x.state = x.c.post(
            x.l + "/settings",
            {"scopeRev": x.state["scopeRev"], "scope": "personal"},
            x.v,
        )
    ask("А теперь дай второй, другой пример.", (2, 2))


def live_output(x, mid, text):
    from ..storage import digest

    body = {k: x.state[k] for k in ("generation", "modeRev", "scopeRev", "lessonId")}
    call = x.c.post(x.l + "/live-calls", dict(body, protocol="course.v2"), x.v)

    def event(kind, **extra):
        reply = x.c.c.post(
            "/internal/course-v2/turn-events",
            headers={"Authorization": "Bearer " + x.secret},
            json={"type": "course.v2." + kind, "callId": call["callId"], **extra},
        )
        assert reply.status_code == 200
        return reply.json()

    assert event("open", ticket=call["ticket"])["status"] == "accepted"
    fields = {
        "deliveryId": mid,
        "contentRev": digest(text),
        "generation": body["generation"],
        "scopeRev": body["scopeRev"],
        "requestId": uid(),
        "playbackId": uid(),
    }
    return event, fields


@pytest.mark.parametrize(("protocol", "history"), [("v1", 0), ("v2", 0), ("v2", 74)])
def test_playback_after_own_receipt(monkeypatch, protocol, history):

    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    x = Session(monkeypatch)
    x.state = x.c.post(
        x.l + "/settings", {"scopeRev": x.state["scopeRev"], "scope": "personal"}, x.v
    )

    def send(text):
        reply = x.c.post(
            x.l + "/messages",
            {"scopeRev": x.state["scopeRev"], "modality": "text", "text": text},
            x.v,
        )
        assert reply["memoryState"] == "ready"
        mid = reply["messageId"]
        x.c.post(
            x.l + "/messages/" + mid + "/shown",
            {"contentRev": 1, "digest": reply["digest"]},
            x.v,
        )
        committed(mid)
        return mid, reply["text"]

    if history:
        from datetime import UTC, datetime

        from ..companion_client import Companion

        prior = Companion("a", "demo", x.subject, "tutor", None, uid())
        for i in range(history):
            prior.write(
                f"practice-{i}",
                uid(),
                "user",
                "Меня зовут Анна" if i == 0 else f"Practice sentence number {i}.",
                datetime.now(UTC).isoformat(),
                end=False,
            )
        projection = prior.context("Practice", 4096)
        assert projection["omitted"] and any(
            f["field"] == "human.name" for f in projection["facts"]
        )
    mid, text = send("Я играю на скрипке. Ответь одним словом.")
    if protocol == "v1":
        x.call()
        for _ in range(2):
            assert x.event("speak", deliveryId=mid)["text"] == text
        send("Я оговорился, играю на альте, а не на скрипке.")
        x.event("speak", 412, deliveryId=mid)
        return
    event, fields = live_output(x, mid, text)
    durations = []
    for seq in range(1, 12):
        start = time.monotonic()
        reply = event("speak", seq=seq, **fields)
        durations.append(round(1000 * (time.monotonic() - start)))
        assert reply["protected"] and reply["text"] == text
    print("Repeated v2 grants, ms", durations, flush=True)
    if history:
        prior.revoke("practice-0")
    else:
        send("Я оговорился, играю на альте, а не на скрипке.")
    assert event("speak", seq=12, **fields) == {"status": "stale"}
    assert event("speak", seq=13, **fields) == {"status": "duplicate"}


def committed(mid):
    pump(mid)
    deadline = time.monotonic() + 60
    while True:
        with connect() as db:
            if db.execute(
                "SELECT state FROM memory_dispatch WHERE source_id=%s", (mid,)
            ).fetchone() == ("committed",):
                break
        assert time.monotonic() < deadline
        time.sleep(0.2)


@pytest.mark.parametrize("shown", [False, True])
def test_interrupted_promise(monkeypatch, shown):
    """A real Memory receipt and a synthetic playback cursor before the count."""
    import re

    from ..companion_client import Companion
    from ..storage import digest

    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    # Browser opens lesson before acknowledging the card, so task.shown
    # is queued in an independent assessment scene before the first message.
    ack = Session.ack

    def open_and_ack(session):
        session.wait()
        session.c.get(session.l)
        ack(session)

    monkeypatch.setattr(Session, "ack", open_and_ack)
    x = Session(monkeypatch)
    x.state = x.c.post(
        x.l + "/settings", {"scopeRev": x.state["scopeRev"], "scope": "personal"}, x.v
    )
    reply = x.c.post(
        x.l + "/messages",
        {
            "scopeRev": x.state["scopeRev"],
            "modality": "text",
            "text": "Пообещай после задания дать два примера о погоде. Ответь одной фразой «После задания дам два примера о погоде» без кавычек.",
        },
        x.v,
    )
    with connect() as db:
        assert db.execute(
            "SELECT state FROM memory_dispatch WHERE eid=%s AND left(scene_id,11)='assessment-'",
            (x.eid,),
        ).fetchall() == [("committed",)]
    assert reply["memoryState"] == "ready"
    mid, text = reply["messageId"], reply["text"]
    count = re.search(r"\b(два|2)\b", text.lower())
    assert count and count.start() > 0
    stop = count.start()
    if shown:
        x.c.post(
            x.l + "/messages/" + mid + "/shown",
            {"contentRev": 1, "digest": reply["digest"]},
            x.v,
        )
        committed(mid)
    event, fields = live_output(x, mid, text)
    assert event("speak", seq=1, **fields)["protected"]
    assert (
        event(
            "playback",
            seq=2,
            **fields,
            segment=0,
            playedSamples=2400,
            totalSamples=2400,
            sampleRate=24000,
            spanStart=0,
            spanEnd=stop,
            complete=False,
        )["status"]
        == "accepted"
    )
    assert event("interrupted", seq=3, **fields)["status"] == "accepted"
    assert event("speak", seq=4, **fields)["status"] == "duplicate"
    with connect() as db:
        assert db.execute(
            "SELECT span_end,complete FROM delivery_parts WHERE delivery=%s", (mid,)
        ).fetchall() == [(stop, False)]
        assert db.execute(
            "SELECT shown_at IS NOT NULL FROM lesson_messages WHERE message_id=%s",
            (mid,),
        ).fetchone() == (shown,)
    if not shown:
        committed(digest([mid, stop]))
    client = Companion("a", "demo", x.subject, "tutor", None, uid())
    packet = client.context("Что ты обещал?")
    assert client.valid(packet["packet_id"])
    assert [(p["promised"], p["fulfilled"]) for p in packet["commitments"]] == (
        [(2, 0)] if shown else []
    )
    # Full commitments live in commitments only. A partial delivery is
    # visible as history and must contain no word beyond the cursor.
    history = [m for m in packet["history"] if m["role"] == "agent"]
    assert len(history) == (0 if shown else 1)
    if not shown:
        assert (
            history[0]["partial"] and history[0]["text"].strip() == text[:stop].strip()
        )
    else:
        assert packet["commitments"][0]["text"] == text
