import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.fixtures.oracles import motion_reference
from services.courses.learning.motion import evaluate
from services.courses.learning.port import Command


def check(points, work, **options):
    cmd = Command(
        schemaVersion="2",
        scope={"app": "a", "tenant": "t", "subject": "p", "enrollmentId": "e"},
        generation=1,
        stateVersion=2,
        editionId="9",
        operationId="op",
        subjectType="motion.v1",
        attempt={
            "attemptId": "a",
            "stepId": "s",
            "variantId": "v",
            "variantRevision": 1,
            "workRevision": 1,
            "mode": "assessment",
            "criteria": [
                {"criterionId": key, "revision": 1, "assistance": []} for key in work
            ],
        },
        submissionId="sub",
        work=work,
        attachmentIds=[],
        evaluationRef="motion",
    )
    result = evaluate(cmd, points, **options)
    result.verify(cmd)
    return result


@pytest.mark.parametrize(
    "points", [*seed()["motion"].values(), {"t": [1, 4, 8, 9], "x": [-1, 2, 2, -3]}]
)
def test_fresh(points):
    ref = motion_reference(points)
    stop = "; ".join(f"с {start} до {end} с" for start, end in ref["stops"]) or "нет"
    work = {
        "stop": stop,
        "distance": f"{ref['distance']} м",
        "velocity": "; ".join(str(v) for v in ref["velocities"]) + " м/с",
        "displacement": f"{ref['displacement']} m",
        "mean-speed": f"{ref['mean_speed']} m/s",
        "justification": "наклон = Δx/Δt",
    }
    result = check(points, work)
    assert result.state == "confirmed"
    assert all(o.level == "complete" for o in result.observations)


def test_independent():
    points = seed()["motion"]["F1"]
    assert (
        check(points, {"stop": "2–4 с", "distance": "10 метров"}).state == "confirmed"
    )
    result = check(
        points,
        {
            "stop": "2-4 с",
            "distance": "2 м",
            "velocity": "+3; 0; −2 м/с",
            "mean-speed": "2,5 м/с",
            "displacement": "+2 м",
        },
    )
    assert [o.level for o in result.observations] == [
        "complete",
        "incorrect",
        "complete",
        "incorrect",
        "complete",
    ]
    assert "интервал" in result.observations[3].reason
    assert "координату" in result.observations[1].reason
    for value, level in [
        ("1,67 м/с", "complete"),
        ("1.66 м/с", "incorrect"),
        ("5/3 м", "partial"),
        ("1.7 m/s", "incorrect"),
    ]:
        assert check(points, {"mean-speed": value}).observations[0].level == level
    assert (
        check(points, {"distance": "10 м"}, confirmed=False).state == "requires_review"
    )
    assert check({}, {"distance": "10 м"}).state == "requires_review"
    assert (
        check(points, {"justification": "делю время на изменение координаты"}).state
        == "requires_review"
    )


def test_counterexample():
    result = check(
        seed()["motion"]["F3"],
        {"velocity": "3; 0; +1,5 м/с", "displacement": "0 м", "stop": "1–3 с"},
    )
    assert [o.level for o in result.observations] == ["partial", "complete", "complete"]
    assert "3 — проверь знак" in result.observations[0].reason
