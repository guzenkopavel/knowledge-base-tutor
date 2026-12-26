"""Проверка двух режимов DeepTutor 37d9d984 на одной синтетической поездке.

Из корня репозитория запустить PYTHONPATH=. .venv/bin/python -B <этот-файл>.
Модель сценарная. Вместо клиента Persea локальный MCP выдаёт тестовую квитанцию.
"""

import json
import os
import runpy
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

probe = runpy.run_path(str(Path(__file__).with_name("persea-deeptutor-dialogue.py")))
runtime = probe["runtime"]
CHART = {
    "type": "line",
    "data": {
        "labels": [0, 2, 4, 6],
        "datasets": [{"label": "Координата, м", "data": [0, 6, 6, 2]}],
    },
}
STUB = """
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("persea")

@mcp.tool()
def show(view: str) -> str:
    "Queue a fixed synthetic view for the lesson."
    return "queued_F1_42" if view == "position" else "unsupported_view_43"

mcp.run(transport="stdio")
"""
SHOW = "mcp_persea_show"


def configure_stub(home):
    root = Path(
        os.environ.get(
            "COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"
        )
    )
    entry = {
        "command": str(root / "venv/bin/python"),
        "args": ["-B", "-c", STUB],
        "enabled_tools": ["show"],
    }
    config = home / "data/user/settings/mcp.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"servers": {"persea": entry}}))


def exercise(api, port, server):
    ask, progress, points = probe["conversation"](api, port, server, probe["COURSE"])
    tool_sets = []
    received = []
    route = []

    def inspect(request, tools):
        tool_sets.append(tools)
        # Observe only the synthetic result returned to the model in THIS round.
        last = request["messages"][-1]
        if last.get("role") != "tool":
            return
        body = str(last["content"])
        if SHOW in body and not route:
            dispatch = SHOW if SHOW in tools else "call_tool"
            route.append(dispatch)
            args = {"view": "position"}
            if dispatch == "call_tool":
                args = {"name": SHOW, "arguments": args}
            server.planned = (dispatch, args)
        for marker in ("queued_F1_42", "unsupported_view_43"):
            if marker in body:
                received.append(marker)

    server.on_tool_request = inspect
    server.planned = ("load_tools", {"names": [SHOW]})
    events = ask("Покажи движение F1.", mcp=["deployment:persea"])
    sid = next(e["session_id"] for e in events if e["type"] == "session")
    assert {"mastery_quiz", "load_tools", "call_tool"} <= tool_sets[0]
    assert "submit_visualization" not in tool_sets[0]
    print(
        "study",
        len(tool_sets[0]),
        "schemas including mastery_quiz, no submit_visualization",
    )
    print("load_tools →", route, received)
    assert received == ["queued_F1_42"]
    assert any(
        e["type"] == "tool_result" and "queued_F1_42" in e["content"] for e in events
    )
    server.planned = (SHOW, {"view": "unknown"})
    events = ask("Можно другой вид?", session_id=sid, mcp=["deployment:persea"])
    assert received == ["queued_F1_42", "unsupported_view_43"]
    assert any(
        e["type"] == "tool_result" and "unsupported_view_43" in e["content"]
        for e in events
    )
    assert not progress().get("pending_question") and not progress()["quiz_attempts"]
    print("next turn → direct call | unsupported view | no attempts")
    ask("Продолжим без показа.", session_id=sid, mcp=[])
    assert SHOW in tool_sets[-1]
    print("turn mcp=[] inherits workspace, schema still offered")

    server.planned = (
        "mastery_quiz",
        {
            "knowledge_point_id": points[0]["id"],
            "question_type": "short",
            "question": "Когда координата на графике убывает?",
            "expected_answer": "4–6 с",
            "visual": {"task": "table_graph", "sources": [{"kb_name": ""}]},
        },
    )
    events = ask("Предложи вопрос с графиком.", session_id=sid, mcp=[])
    pending = progress()["pending_question"]
    assert pending["prompt"] and not pending.get("visual_context")
    assert "table_graph" not in json.dumps(events, ensure_ascii=False)
    print("mastery_quiz | blank visual source → text card")

    tool_sets.clear()
    server.planned = (
        "submit_visualization",
        {
            "visualizer": "chartjs",
            "payload": json.dumps(CHART, ensure_ascii=False),
            "title": "Поездка F1",
            "description": "График координаты от времени",
            "alt_text": "Четыре отметки времени от нуля до шести секунд.",
        },
    )
    events = list(
        probe["turn"](
            port,
            {
                "type": "start_turn",
                "capability": "visualize",
                "language": "en",
                "tools": [],
                "mcp": [],
                "client_submission_id": uuid.uuid4().hex,
                "content": "Построй график координаты F1 по таблице времени и координаты.",
            },
            timeout=30,
        )
    )
    assert events[-1]["type"] == "done" and server.planned is None
    assert "submit_visualization" in tool_sets[0] and "mastery_quiz" not in tool_sets[0]
    result = next(e["metadata"] for e in events if e["type"] == "result")
    assert result["schema_version"] == "deeptutor.visualization/v1"
    assert result["render_type"] == "chartjs" and result["payload"]["data"] == CHART
    assert not result["interaction"]["events"]
    assert any(e["type"] == "content" and "```json" in e["content"] for e in events)
    assert progress()["pending_question"] == pending and not progress()["quiz_attempts"]
    print(
        "visualize | Chart.js both as code and v1 payload, no interaction events | original card still pending"
    )


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.object(runtime, "gateway", probe["scripted_gateway"]),
    ):
        configure_stub(Path(tmp))
        with runtime.runtime(Path(tmp)) as (api, port, server, _):
            exercise(api, port, server)
