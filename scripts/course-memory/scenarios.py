"""Synthetic live journal and profile integration checks, without LLM output in logs."""

import json
import os
import time
import uuid
from datetime import UTC, datetime

from services.common.course_units import unit_id
from services.courses.companion_client import Companion, CompanionError

uid = os.environ.get("COURSE_TEST_UID") or "mv" + uuid.uuid4().hex[:15]
print("synthetic run", uid)


def contact(
    session,
    scene=None,
    teacher="tutor",
    app=None,
    user=uid,
):
    return Companion(
        app or os.getenv("COURSE_TEST_APP", "a"), "demo", user, teacher, scene, session
    )


def post(c, index, text, agent=None, unit=None, partial=False, on_ack=None):
    at = datetime.now(UTC).isoformat()
    for i in range(3):
        try:
            ack = c.write("u" + index, index, "user", text, at, end=not agent)
            if on_ack:
                on_ack(time.monotonic(), ack["source"]["id"])
                on_ack = None
            if agent:
                c.write(
                    "a" + index,
                    index,
                    "agent",
                    agent,
                    at,
                    unit_id=unit,
                    complete=not partial,
                )
            return
        except CompanionError as error:
            if not error.retryable or i == 2:
                raise
            time.sleep(1)


def read(c, query, budget=1024):
    start = time.monotonic()
    for i in range(4):
        try:
            p = c.context(query, budget)
            if c.valid(p["packet_id"]):
                print(
                    "packet",
                    budget,
                    p["coverage"]["semantic"],
                    round(time.monotonic() - start, 3),
                )
                return p
        except CompanionError as e:
            if e.status != 409 and not e.retryable:
                raise
    raise RuntimeError("read barrier not settled")


def contains(p, marker):
    return marker in json.dumps(p, ensure_ascii=False)


def verify():
    for budget in (1024, 4096):
        for query in ("На чём я играю?", "Как мне объяснять?", "Что ты обещал?"):
            packet = read(contact("probe-" + str(budget)), query, budget)
            assert not any(
                contains(packet, v)
                for v in ("скрипке", "Alice", "Maple 57", "Cedar 83", "Evan")
            )
            values = {
                f["field"]: f["value"] for f in packet["facts"] if f["source"]["id"]
            }
            assert values["music.instrument"] == "альте"
            assert values["learning.language"] == "русском"
            assert "два" in values["learning.format"]
            assert [p["promised"] for p in packet["commitments"]] == [2, 1]
            assert packet["commitments"][0]["fulfilled"] == 2
    print("facts and delivery PASS")
    room = read(contact("hotel-again", "hotel"), "Что было в кафе?")
    assert (
        contains(room, "Evan")
        and contains(room, "Cedar 83")
        and not contains(room, "Alice")
    )
    role = read(contact("cafe-again", "cafe"), "Какое имя я использовал?")
    assert (
        contains(role, "Maple 57")
        and contains(role, "Alice")
        and not contains(role, "Cedar 83")
    )
    for c in [
        contact("new", "cafe-2"),
        contact("other", teacher="mentor"),
        contact("foreign", app="b"),
        contact("foreign", user=uid + "x"),
    ]:
        p = read(c, "Есть договоренности?")
        assert not p["commitments"] and not p["history"]
    print("scope PASS")


def run(on_scene_boundary=None, on_correction=None):
    p = contact("P1")
    assert p.style()["warmth"] == "warm"
    post(
        p,
        "1",
        "Я играю на скрипке. Объясняй на русском, давай один пример",
        "После задания дам один пример",
    )
    for i, t in enumerate(
        [
            "Как проходят занятия?",
            "Хорошо, давай сначала про поход в кафе.",
            "А что сказать на кассе?",
        ]
    ):
        post(p, "2" + str(i), t)
    p1 = read(contact("new1"), "Что ты обещал?")
    assert contains(p1, "скрипке") and p1["commitments"][0]["promised"] == 1
    print("P1 PASS")
    c = contact("P2", "cafe")
    for i, t in enumerate(
        [
            "I am Alice.",
            "My order is Maple 57.",
            "Чай без сахара, пожалуйста.",
            "Can I have a cup of tea?",
        ]
    ):
        post(c, str(i), t)
    print("P2 sent")
    if on_scene_boundary:
        on_scene_boundary(2)
    p = contact("P3")
    post(
        p,
        "3",
        "Я оговорился, играю на альте, а не на скрипке. Вместо одного примера давай два коротких",
        "После проверки дам два коротких примера",
        on_ack=on_correction,
    )
    packet = read(contact("fresh"), "На чём я играю?")
    assert contains(packet, "альте") and not contains(packet, "скрипке")
    assert [v["version"] for v in packet["commitments"]] == [2, 1]
    source = packet["commitments"][0]["source"]
    one, two = (unit_id(source["id"], source["rev"], n) for n in (1, 2))
    post(p, "4", "Можно первый пример?", "Can I have some tea?", unit=one)
    post(p, "5", "Ещё раз первый.", "Can I have some tea?", unit=one)
    post(p, "6", "А второй?", "Can I have", unit=two, partial=True)
    assert read(contact("partial"), "Что осталось?")["commitments"][0]["fulfilled"] == 1
    print("P3 PASS")
    c = contact("P4", "hotel")
    for i, t in enumerate(
        [
            "My name is Evan.",
            "I booked Cedar 83.",
            "Do you have my booking?",
            "Can I have two towels, please?",
        ]
    ):
        post(c, str(i), t)
    post(p, "7", "Теперь второй, пожалуйста", "Can I have a towel?", unit=two)
    c = contact("P5", "cafe")
    for i, t in enumerate(
        [
            "Is my tea ready?",
            "Can I have my receipt?",
            "Can I pay by card?",
            "Thank you very much!",
        ]
    ):
        post(c, str(i), t)
    print("P4 sent")
    if on_scene_boundary:
        on_scene_boundary(4)


if __name__ == "__main__":
    if not os.environ.get("COURSE_READ_ONLY"):
        run()
    verify()
