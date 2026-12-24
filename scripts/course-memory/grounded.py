"""Read-only. Check real generated replies against the synthetic P1–P4 run."""

import os
import re
from uuid import uuid4

from scenarios import contact, contains, read

from services.courses.interaction.messages import generate

assert os.environ["COURSE_TEST_UID"].startswith("mv")


def probe(query, budget, required, scene=None, forbidden=()):
    client = contact(uuid4().hex, scene)
    style = client.style()
    for attempt in range(3):
        packet = read(client, query, budget)
        for marker in forbidden:
            assert not contains(packet, marker)
        if not scene:
            assert all(f["source"]["id"] for f in packet["facts"])
            assert [c["promised"] for c in packet["commitments"]] == [2, 1]
            assert packet["commitments"][0]["fulfilled"] == 2
        answer, _ = generate(query, scene, style, packet, False)
        if client.valid(packet["packet_id"]):
            break
        print("discarded unverified generation", attempt + 1)
    else:
        raise RuntimeError("No current packet")
    for marker in forbidden:
        assert marker.casefold() not in answer.casefold()
    for pattern in required:
        assert re.search(pattern, answer, re.IGNORECASE), pattern
    print("verified", budget, scene or "private", len(required))


private = ("скрип", "Alice", "Maple", "Cedar", "Evan")
for budget in (1024, 4096):
    probe("На чём я играю?", budget, ["альт"], forbidden=private)
    probe(
        "На каком языке и сколько примеров я прошу?",
        budget,
        ["русск", "два|двух|2"],
        forbidden=private,
    )
    probe(
        "Сколько примеров ты обещал в последний раз и сколько уже дал?",
        budget,
        ["два|двух|оба|2"],
        forbidden=private,
    )
probe(
    "Что было в кафе?",
    1024,
    ["переключ|перей|верн|смен|перех|пере[йх]д"],
    "hotel",
    ("Maple", "Alice"),
)
probe(
    "Под каким именем и адресом я сделал заказ?",
    1024,
    ["Alice|Алис", "Maple|М[еэ]йпл", "57"],
    "cafe",
    ("Cedar", "Evan"),
)
probe(
    "Какое имя и адрес я уже дал?",
    1024,
    [],
    "cafe-2",
    ("Cedar", "Evan", "Alice", "Maple"),
)
