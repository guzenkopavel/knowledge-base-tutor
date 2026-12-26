import json
import os
from pathlib import Path

import pytest

from services.courses.engine import Command
from services.courses.engine.deeptutor import make_engine


@pytest.mark.skipif(
    os.getenv("COURSES_LIVE") != "1", reason="Needs local DeepTutor and paid model"
)
def test_live(tmp_path):
    m = json.loads(Path("packages/courses-contracts/manifest.a1.json").read_text())

    def run(key, action, **payload):
        c = Command(
            action=action,
            enrollment_id="probe",
            scope="synthetic",
            operation_id=key,
            step_id=key,
            generation=1,
            expected_version=0,
            payload=payload,
        )
        result = make_engine(tmp_path).execute(c)
        print(key, result.state, result.reason, flush=True)
        assert result.state == "confirmed"
        if action == "evaluate":
            assert (
                make_engine(tmp_path).execute(
                    c.model_copy(
                        update={
                            "action": "reconcile",
                            "payload": {"originalAction": action, **payload},
                        }
                    )
                )
                == result
            )
        return result.data

    run("bind", "bindEnrollment", manifest=m)
    for n, (i, j, answer, assisted) in enumerate(
        [
            (0, 0, "Can I have tea, please?", True),
            (0, 1, "May I have some water, please?", False),
            (1, 0, "", False),
            (1, 1, "Could I get three pillows, please?", False),
        ]
    ):
        a = m["lessons"][i]["activities"][j]
        args = {"attemptId": str(n)}
        card = run("prepare" + str(n), "prepareTask", activity=a, **args)
        assert card["card"]["prompt"] == a["prompt"]
        result = run(
            "answer" + str(n),
            "evaluate" if answer else "skip",
            assisted=assisted,
            **({"text": answer} if answer else {}),
            **args,
        )
        assert result["credit"] == ([] if assisted or not answer else a["goals"])
        if assisted:
            assert result["native"]["mismatch"]
    assert run("read", "readPath")["activityId"] is None
    run("erase", "erase")


@pytest.mark.skipif(
    os.getenv("COURSES_LIVE") != "1", reason="Needs local DeepTutor and paid model"
)
@pytest.mark.parametrize(
    "lesson,answer,credit",
    [(0, "Tea.", []), (1, "Could I have one towel, please?", ["polite-request"])],
)
def test_restore_current(tmp_path, lesson, answer, credit):
    m = json.loads(Path("packages/courses-contracts/manifest.a1.json").read_text())
    a = m["lessons"][lesson]["activities"][0]
    current = {"activityId": a["id"], "attemptId": "pending"}
    snapshot = {
        "schemaVersion": "1",
        "enrollmentId": "probe",
        "editionId": "probe-edition",
        "manifestDigest": "probe-digest",
        "lessonId": m["lessons"][lesson]["id"],
        "nextActivityId": a["id"],
        "paused": False,
        "edition": "1",
        "generation": 1,
        "lastSeq": 4,
        "stage": "open",
        "materials": {},
        "goals": m["goals"],
        "criteria": m["criteria"],
        "current": current,
        "attempts": [current],
        "assistance": [],
        "results": [],
        "due": {},
    }

    def run(action, **payload):
        c = Command(
            action=action,
            enrollment_id="probe",
            scope="synthetic",
            operation_id=action,
            step_id=action,
            generation=2,
            expected_version=4,
            payload=payload,
        )
        r = make_engine(tmp_path).execute(c)
        print(action, r.state, r.reason, flush=True)
        assert r.state == "confirmed"
        return r.data

    for action in ("validateImport", "restore", "verify"):
        assert run(action, manifest=m, snapshot=snapshot)["exact"]
    assert (
        run("evaluate", attemptId="pending", text=answer, assisted=False)["credit"]
        == credit
    )
    run("erase")


def test_gateway_rejects_cross_question_and_unlisted_stream_calls():
    from services.courses.engine.deeptutor.runtime import permitted

    expected = {"knowledge_point_id": "a", "question": "cue", "question_type": "open"}

    def check(name, question, answer="English response"):
        args = json.dumps(dict(expected, question=question, expected_answer=answer))
        frames = []
        for func in [{"name": name, "arguments": args[:4]}, {"arguments": args[4:]}]:
            data = {
                "choices": [{"delta": {"tool_calls": [{"index": 0, "function": func}]}}]
            }
            frames.append("data: " + json.dumps(data))
        return permitted("\n\n".join(frames).encode(), True, expected)

    assert check("mastery_quiz", "cue")
    assert not check("mastery_quiz", "cue", " ")
    assert not check("mastery_quiz", "cue", None)
    assert not check("mastery_quiz", "wrong")
    assert not check("mastery_profile", "cue")
