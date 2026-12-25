"""Проверка смены карты с открытым вопросом в DeepTutor 37d9d984.

Запуск из корня репозитория
PYTHONPATH=. .venv/bin/python -B KnowledgeBase/discovery/experiments/persea-deeptutor-path.py
Временный сервер, сценарная модель и синтетическая задача из пробы диалога.
Проверяется REST-редактор карты, без вызова mastery_revise от лица ученика.
"""

import copy
import runpy
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

probe = runpy.run_path(str(Path(__file__).with_name("persea-deeptutor-dialogue.py")))
runtime = probe["runtime"]


def exercise(api, port, server):
    course = copy.deepcopy(probe["COURSE"])
    course["modules"][0]["knowledge_points"].append(
        {"name": "Проекция скорости", "type": "procedure"}
    )
    ask, progress, points = probe["conversation"](api, port, server, course)
    path = progress()["book_id"]

    def topic():
        return api.get("topics/" + path).raise_for_status().json()

    initial = topic()
    module = initial["map"]["modules"][0]
    speed, projection = [{k: p[k] for k in ("id", "name", "type")} for p in points]

    def edit(revision, rows):
        body = {"id": module["id"], "name": module["name"], "knowledge_points": rows}
        deadline = time.monotonic() + 5
        while True:
            response = api.put(
                "topics/" + path + "/map",
                json={"expected_revision": revision, "modules": [body]},
            )
            # done может ненадолго опережать освобождение блокировки пути.
            # Конфликт версий и неизвестный исход запроса не повторяем.
            if (
                response.status_code != 409
                or "active session" not in response.text
                or time.monotonic() >= deadline
            ):
                return response
            assert topic()["path_revision"] == revision
            time.sleep(0.15)

    server.planned = (
        "mastery_quiz",
        {
            "knowledge_point_id": speed["id"],
            "question_type": "short",
            "question": probe["PROMPT"],
            "expected_answer": probe["KEY"],
        },
    )
    events = ask("Предложи задачу на скорость.")
    session = next(e for e in events if e["type"] == "session")
    question = progress()["pending_question"]["question_id"]
    version = topic()["path_revision"]
    assert version > initial["path_revision"]
    stale = edit(initial["path_revision"], [projection, speed])
    assert stale.status_code == 409 and topic()["path_revision"] == version

    edit(version, [projection, speed]).raise_for_status()
    reordered = topic()
    current = reordered["map"]["modules"][0]["knowledge_points"]
    assert [p["id"] for p in current] == [projection["id"], speed["id"]]
    assert progress()["pending_question"]["question_id"] == question

    # Под тем же входным id передаём другое содержание учебной цели.
    edit(
        reordered["path_revision"], [projection, dict(speed, name="Длина пути")]
    ).raise_for_status()
    updated = topic()
    changed = updated["map"]["modules"][0]["knowledge_points"]
    assert changed[0]["id"] == projection["id"]
    assert changed[1]["id"] != speed["id"] and changed[1]["name"] == "Длина пути"
    state = progress()
    assert not state.get("pending_question") and not state["quiz_attempts"]
    tail = (
        api.get("progress/" + path + "/events", params={"after_revision": version})
        .raise_for_status()
        .json()["events"]
    )
    edits = [e for e in tail if e["event_type"] == "topic.map_edited"]
    assert [e["revision"] for e in edits] == [
        reordered["path_revision"],
        updated["path_revision"],
    ]
    identities = edits[-1]["payload"]["identity_map"]
    assert speed["id"] in identities["dropped"]
    assert changed[1]["id"] in identities["minted"]
    replay = list(
        probe["turn"](
            port,
            {
                "type": "subscribe_turn",
                "turn_id": session["turn_id"],
                "after_seq": session["seq"],
            },
            timeout=20,
        )
    )
    assert replay[-1]["type"] == "done"
    assert any(probe["PROMPT"] in str(e) for e in replay)
    assert not progress().get("pending_question")
    print("stale 409 | reorder kept card | changed objective got fresh id")
    print("no pending question, no attempts | replay still contains old prompt")


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.object(runtime, "gateway", probe["scripted_gateway"]),
        runtime.runtime(Path(tmp)) as (api, port, server, _),
    ):
        exercise(api, port, server)
