"""T004 isolated, synthetic, live HTTP+WebSocket smoke."""

import json
import tempfile
import uuid
from pathlib import Path

from .runtime import runtime
from .wire import prepare, topic, turn


def run(index, foreign=None):
    from services.courses.rules import evaluate

    from .runtime import permitted

    with tempfile.TemporaryDirectory() as name:
        home = Path(name)
        m = json.loads(Path("packages/courses-contracts/manifest.a1.json").read_text())
        a = m["lessons"][index]["activities"][0]
        with runtime(home) as (api, port, server, audit):
            assert api.get("topics").json()["topics"] == []
            if foreign:
                assert api.get("topics/" + foreign).status_code in (403, 404)
            body = topic(m)
            api.post("topics", json=body).raise_for_status()  # discard receipt
            (row,) = api.get("topics").json()["topics"]
            assert row["name"] == body["name"]
            path = row["path_id"]
            module = row["map"]["modules"][index]
            kp = module["knowledge_points"][0]["id"]
            base = {
                "type": "start_turn",
                "capability": "mastery_path",
                "workspace_mode": "mastery_path",
                "mastery_path_id": path,
                "mastery_session_mode": "study",
                "language": "en",
                "memory_references": [],
                "tools": [],
            }
            server.allow_quiz = True
            server.required = {
                "knowledge_point_id": kp,
                "question_type": "open",
                "question": a["prompt"] + " " + a["cue"],
            }
            for name in ["mastery_profile", "mastery_void", "memory_write", "shell"]:
                call = {
                    "function": {"name": name, "arguments": json.dumps(server.required)}
                }
                assert not permitted(
                    json.dumps(
                        {"choices": [{"message": {"tool_calls": [call]}}]}
                    ).encode(),
                    False,
                    server.required,
                )
            events = list(
                turn(
                    port,
                    dict(
                        **base,
                        client_submission_id=uuid.uuid4().hex,
                        content=prepare(kp, a),
                    ),
                )
            )
            (quiz,) = [
                e["metadata"]["tool_metadata"]["mastery_quiz"]
                for e in events
                if "mastery_quiz" in e.get("metadata", {}).get("tool_metadata", {})
            ]
            assert (
                quiz["knowledge_point_id"] == kp
                and quiz["pending_question"]["prompt"] == server.required["question"]
            )
            qid = quiz["question_id"]
            sid = next(e["session_id"] for e in events if e.get("session_id"))
            server.allow_quiz = False
            answer = (
                "Can I have two towels, please?" if index else "Can I have tea, please?"
            )
            request = dict(
                **base,
                session_id=sid,
                client_submission_id=uuid.uuid4().hex,
                content=answer,
                mastery_answer={"question_id": qid, "text": answer},
            )
            stream = turn(port, request)
            first = next(e for e in stream if e.get("turn_id"))
            stream.close()
            replay = list(
                turn(
                    port,
                    {
                        "type": "subscribe_turn",
                        "turn_id": first["turn_id"],
                        "after_seq": first.get("seq", 0),
                    },
                )
            )
            assert replay[-1]["type"] == "done", replay[-1]["type"]
            assert all(
                e.get("content") == "mastery_quiz"
                for e in events + replay
                if e["type"] == "tool_call"
            )
            row = api.get("topics/" + path).raise_for_status().json()
            (attempt,) = (
                api.get("progress/" + path).raise_for_status().json()["quiz_attempts"]
            )
            assert (
                attempt["question_id"] == qid
                and attempt["knowledge_point_id"] == kp
                and attempt["is_correct"]
            )
            if index == 0:
                assert (
                    attempt["independent"]
                    and not evaluate(a, answer, True, m["criteria"])["credit"]
                )
            assert audit[0] == ["mastery_quiz"]
        assert not any(p.is_file() for p in (home / "data/memory").rglob("*"))
        assert not any(
            answer in p.read_text() for p in (home / "data/user/logs").glob("*.jsonl")
        )
        print(
            a["id"],
            "revision",
            row["path_revision"],
            "attempts 1, replay OK, memory clean",
            flush=True,
        )
        return path


if __name__ == "__main__":
    run(1, run(0))
