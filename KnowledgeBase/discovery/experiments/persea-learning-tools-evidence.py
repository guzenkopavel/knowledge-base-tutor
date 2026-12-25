"""Проверка SRC-34 и SRC-36 на синтетических строках без БД, модели и пользовательских данных.

Из корня: PYTHONPATH=. .venv/bin/python -B KnowledgeBase/discovery/experiments/persea-learning-tools-evidence.py
Скрипт вызывает функции расчёта Courses. Сбор событий и права проверяются отдельно.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from services.courses.learning import effectiveness as effects

DATA = (
    Path(__file__).resolve().parents[2]
    / "SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json"
)
START = datetime(2026, 1, 10, tzinfo=UTC)
METHOD = {"id": "predict-and-compare", "revision": 1}
STEPS = {
    "before": "assessment",
    "first": "assessment",
    "transfer": "transfer",
    "repeat": "review",
}


def study(criterion):
    return effects.Study(
        edition="synthetic",
        step="practice",
        placement="tool",
        criterion=criterion,
        baseline="incorrect",
        assessment="first",
        transfer="transfer",
        review="repeat",
    )


def sample_rows(tool, outcomes, revision=1):
    resource = {"id": tool, "revision": revision}
    steps = {"practice": {"method": METHOD}}
    for key, mode in STEPS.items():
        steps[key] = {
            "mode": mode,
            "method": METHOD,
            "variant": {"id": key, "revision": 1},
        }
    manifest = {"placements": {"tool": {"resource": resource}}, "steps": steps}
    training = {
        "attempt": "shown",
        "exposure": "shown",
        "resource": resource,
        "method": METHOD,
        "recommended": ["tool"],
        "used": ["tool"],
        "embedded": [],
        "help": [],
        "feedback": "useful",
        "step": "practice",
        "shown": START,
        "submitted": None,
    }
    rows = []
    for key, days, result in zip(STEPS, (-1, 1, 2, 8), (False, *outcomes), strict=True):
        if result is None:
            continue
        rows.append(
            {
                **training,
                "attempt": key,
                "step": key,
                "submitted": START + timedelta(days=days),
                "observation": key,
                "mode": STEPS[key],
                "actual_method": METHOD,
                "variant": key,
                "variant_revision": 1,
                "status": "current",
                "familiar": False,
                "decision": {
                    "level": "complete" if result else "incorrect",
                    "assistance": [],
                    "uncertain": False,
                },
            }
        )
    rows.insert(1, training)
    return rows, manifest


def synthetic_group(tool, criterion, counts, *, revision=1):
    # Проверенные и успешные задаются как входы, а не результат обучения.
    samples = []
    for index in range(20):
        values = [
            None if index >= checked else index < passed for checked, passed in counts
        ]
        rows, manifest = sample_rows(tool, values, revision)
        samples.append(effects._sample(rows, manifest, study(criterion)))
    assert len({s[0] for s in samples}) == 1
    return effects._aggregate(
        [(outcomes, reaction) for _, outcomes, reaction in samples]
    )


def metric(eligible, checked, succeeded):
    return {
        "state": "observed",
        "eligible": eligible,
        "checked": checked,
        "succeeded": succeeded,
        "unknown": eligible - checked,
    }


def check_transition(tool, expected):
    # Вторая задача дана десяти. Меняем только состав тех, кто её выполнил.
    # Проверяем пределы сводки на синтетических данных, без срезов реальных людей.
    for reached, prior_successes in (
        (set(range(10)), 10),
        ({*range(6), *range(12, 16)}, 6),
    ):
        samples = []
        for i in range(20):
            first = i < 12 if i < 16 else None
            transfer = i < 5 if i in reached else None
            repeat = i < 6 if i < 8 else None
            rows, manifest = sample_rows(tool, [first, transfer, repeat])
            _, outcomes, reaction = effects._sample(rows, manifest, study("visibility"))
            samples.append((outcomes, reaction))
        assert effects._aggregate(samples) == expected
        paired = [
            row["transfer"]
            for row, _ in samples
            if row["assessment"] is True and row["transfer"] is not None
        ]
        assert (sum(paired), len(paired)) == (5, prior_successes)
        print(
            f"А-17 | identical summary | transfer after first success: 5/{len(paired)} of 12"
        )


def main():
    fixture = json.loads(DATA.read_text())
    examples = {ex["id"]: ex for ex in fixture["examples"]}
    assert fixture["format"] == "persea.lesson-tools.example/1"
    tools = {ex: {t["tool"] for t in item["tools"]} for ex, item in examples.items()}
    app = "appsec.compare@1"
    g6 = next(
        key
        for key, item in examples.items()
        if item["generatedExample"].get("id") == "G6@1"
    )
    g9 = "physics.compare@1"
    assert {"timeline@1", "case-view@1", "worksheet@1"} <= tools[app]
    assert {"time-control@1", "interval@1", "ruler@1"} <= tools[g6]
    assert "plot@1" in tools[g9] and "interval@1" in tools[g9]
    assert examples[g9]["submission"] == [
        "span.bounds",
        "calculation.expression",
        "defence.statement",
    ]

    a = synthetic_group(app, "visibility", [(16, 12), (10, 5), (8, 6)])
    assert a["usability"] == {"useful": 20}
    assert a["assessment"] == metric(20, 16, 12)
    assert a["transfer"] == metric(20, 10, 5)
    assert a["review"] == metric(12, 8, 6)
    print(
        "А-17 | 20 useful | first 12/16 of 20 | transfer 5/10 of 20 | repeat 6/8 of 12"
    )

    check_transition(app, a)

    # Та же численность группы и те же пять известных успехов, но половина охвата.
    alternate = synthetic_group(
        app, "visibility", [(16, 12), (5, 5), (8, 6)], revision=2
    )
    assert alternate["transfer"] == metric(20, 5, 5)
    assert alternate["transfer"]["succeeded"] == a["transfer"]["succeeded"]
    assert alternate["transfer"]["checked"] * 2 == a["transfer"]["checked"]
    print("А-17 | transfer 5/10 vs 5/5 | same 5 known successes, coverage halved")

    b = synthetic_group(g6, "stop", [(5, 5), (4, 4), (3, 3)])
    assert b["assessment"] == metric(20, 5, 5)
    assert b["transfer"] == b["review"] == {"state": "insufficient"}
    print("G6 | first 5/5 of 20 | transfer and repeat hidden")

    c = synthetic_group(g9, "distance", [(15, 10), (10, 6), (7, 5)])
    assert c["assessment"] == metric(20, 15, 10)
    assert c["transfer"] == metric(20, 10, 6)
    assert c["review"] == metric(10, 7, 5)
    assert effects._aggregate([]) == {"state": "unmeasured"}
    print("G9 | existing comparison transfer 6/10 of 20 | missing editor unmeasured")

    # Успех второй попытки не заменяет первую. Лайк не восстанавливает самостоятельность.
    plan = study("visibility")
    for reason in ("help", "familiar", "dispute", "late"):
        rows, manifest = sample_rows(app, [True, True, True])
        first = rows[2]
        retry = {
            **first,
            "attempt": "retry",
            "submitted": first["submitted"] + timedelta(minutes=15),
        }
        rows.insert(3, retry)
        if reason == "help":
            first["decision"] = dict(first["decision"], assistance=["prompt"])
        elif reason == "familiar":
            first["familiar"] = True
        elif reason == "dispute":
            first["status"] = "disputed"
        else:
            rows[-1]["submitted"] = first["submitted"] + timedelta(days=46)
        _, outcomes, _ = effects._sample(rows, manifest, plan)
        assert outcomes == {
            "assessment": True if reason == "late" else None,
            "transfer": True,
            "review": None,
        }
    print("Assistance, familiarity, dispute, late review and retry | OK")


if __name__ == "__main__":
    main()
