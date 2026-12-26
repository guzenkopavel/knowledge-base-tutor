"""Как соотносятся отчёт по источникам, черновик и подтверждённый путь.

Синтетическая подборка и ответы модели, настоящий HTTP API DeepTutor 37d9d984.
Содержимое PDF, качество обучения и реальные права доступа эта проба не проверяет.
"""

import json
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

probe = runpy.run_path(str(Path(__file__).with_name("persea-deeptutor-dialogue.py")))
runtime = probe["runtime"]


def exercise(api, server):
    topic = {
        "name": "Движение",
        "goal": "Различить остановку и возвращение, затем определить проекцию скорости.",
        "sources": [
            {
                "kind": "notebook",
                "client_ref": "dataset",
                "label": "Две синтетические записи",
                "excerpt": "Таблица времени и координат. Для графика важен знак наклона.",
                "metadata": {"documents": ["table.pdf", "slope.pdf"]},
            }
        ],
    }
    table = {
        "name": "Координаты",
        "materials": ["table.pdf"],
        "knowledge_points": [{"name": "Показать остановку", "type": "procedure"}],
    }
    slope = {
        "name": "График",
        "materials": ["slope.pdf"],
        "knowledge_points": [{"name": "Определить знак наклона", "type": "procedure"}],
    }

    def draft(modules, must_cover=()):
        server.plain_text = json.dumps({"modules": modules}, ensure_ascii=False)
        return (
            api.post("topics/draft", json={**topic, "must_cover": list(must_cover)})
            .raise_for_status()
            .json()
        )

    before = api.get("topics").raise_for_status().json()
    bad = draft([table, {**slope, "name": ""}])
    print(
        "coverage",
        bad["coverage"],
        "discarded",
        bad["discarded_module_count"],
        "remaining",
        len(bad["modules"]),
    )
    assert bad["coverage"]["covered"] == bad["coverage"]["documents"] == 2
    assert bad["discarded_module_count"] == 1 and len(bad["modules"]) == 1
    assert bad["modules"][0]["name"] == table["name"]
    assert "materials" not in bad["modules"][0]
    unknown = draft([{k: v for k, v in table.items() if k != "materials"}])
    assert not unknown["coverage"]["reported"] and not unknown["coverage"]["missing"]
    incomplete = draft([table])
    assert [d["document"] for d in incomplete["coverage"]["missing"]] == ["slope.pdf"]
    # Исправление имитирует модель. must_cover сам по себе его не гарантирует.
    good = draft([table, slope], ["slope.pdf"])
    assert len(good["modules"]) == 2 and good["discarded_module_count"] == 0
    assert api.get("topics").raise_for_status().json() == before
    print("no route saved by draft | no report differs from missing slope.pdf")
    modules = good["modules"]
    first, second = [m["knowledge_points"][0] for m in modules]
    first.update(client_ref="stop", topic_source_refs=["dataset"])
    second.update(
        prerequisite_refs=["stop"],
        topic_source_refs=["dataset"],
        required_visual_tasks=["table_graph"],
    )
    created = api.post("topics", json={**topic, "modules": modules})
    path = created.raise_for_status().json()["path_id"]
    active = api.get("topics/" + path).raise_for_status().json()
    source = active["sources"][0]["id"]
    saved = [m["knowledge_points"][0] for m in active["map"]["modules"]]
    assert saved[0]["id"] != first["id"]
    assert saved[1]["prerequisite_ids"] == [saved[0]["id"]]
    assert all(pt["topic_source_ids"] == [source] for pt in saved)
    print("confirmed", len(saved), "resolved prerequisite and source refs, fresh ids")
    progress = api.get("progress/" + path).raise_for_status().json()
    graph = progress["modules"][1]["knowledge_points"][0]
    assert graph["id"] == saved[1]["id"] and graph["required_visual_tasks"] == []
    print("POST topics accepted table_graph, stored required_visual_tasks=[]")
    routes = api.get("topics").raise_for_status().json()
    second["topic_source_refs"] = ["unresolved"]
    assert api.post("topics", json={**topic, "modules": modules}).status_code == 422
    assert api.get("topics").raise_for_status().json() == routes
    print("unresolved source -> 422, no extra route")


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.object(runtime, "gateway", probe["scripted_gateway"]),
        runtime.runtime(Path(tmp)) as (api, port, server, _),
    ):
        exercise(api, server)
