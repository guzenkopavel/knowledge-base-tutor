"""Independent defensive design examples for the subject port."""

import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.fixtures.oracles import CASE_ANSWERS, WORKSHEET
from services.courses.learning.appsec import evaluate
from services.courses.learning.curriculum import bindings
from services.courses.learning.port import Command

CASES = seed()["cases"]


def command(work, variant="A-17", criteria=(), assistance=None, mode="assessment"):
    rubric = bindings("mobile-appsec")["criteria"]
    return Command.model_validate(
        {
            "scope": {
                "app": "a",
                "tenant": "sample",
                "subject": "owner",
                "enrollmentId": "appsec",
            },
            "generation": 1,
            "stateVersion": 6,
            "editionId": "one",
            "operationId": "evaluate",
            "schemaVersion": "2",
            "subjectType": "appsec.v1",
            "submissionId": "submitted",
            "attempt": {
                "attemptId": "work",
                "stepId": "tablet",
                "variantId": variant,
                "variantRevision": 1,
                "mode": mode,
                "workRevision": 2,
                "criteria": [
                    {
                        "criterionId": key,
                        "revision": rubric[key]["criterion"]["revision"],
                        "assistance": (assistance or {}).get(key, []),
                    }
                    for key in criteria or rubric
                ],
            },
            "work": work,
            "attachmentIds": [],
            "evaluationRef": "rubric",
        }
    )


def answer(name, alternative=0):
    expected = CASE_ANSWERS[name]
    return {
        "retention": expected["retention"],
        "visibility": expected["visibility"],
        "authorship": expected["authorship"][alternative],
    }


def levels(result):
    return {o.criterionId: o.level for o in result.observations}


@pytest.mark.parametrize(
    ("variant", "alternative"), [("A-17", 0), ("A-17", 1), ("report", 0)]
)
@pytest.mark.parametrize("columns", [True, False])
def test_two_choices_and_new_case(variant, alternative, columns):
    work = answer(variant, alternative)
    if not columns:
        work = {"answer": " ".join(work.values())}
    cmd = command(
        work, variant, mode="transfer" if variant == "report" else "assessment"
    )
    result = evaluate(cmd, CASES)
    result.verify(cmd)
    assert result.state == "confirmed", result.observations
    assert len(result.observations) == 4
    assert all(
        o.level == "complete" and not o.assistance and o.part in work
        for o in result.observations
    )
    assert not any(
        term in result.model_dump_json() for term in ("Junior", "Middle", "Senior")
    )


def test_personal_assignment_and_translation():
    text = (
        "Anna can reopen her saved draft when she returns. "
        "Boris cannot see the title, preview or content. "
        "Send as Anna after she logs in and confirms her permission."
    )
    cmd = command({"answer": text}, "A-17-en")
    assert set(levels(evaluate(cmd, CASES)).values()) == {"complete"}
    fields = {
        "variantId": "tablet",
        "revision": 1,
        "owner": "Ирина",
        "other": "Павел",
        "evaluationRef": "rubric",
    }
    cmd = command(
        {"answer": "Павел не видит ни заголовок, ни текст, ни превью."},
        "tablet",
        ["visibility"],
    )
    assert levels(evaluate(cmd, fields)) == {"visibility": "complete"}
    assert (
        evaluate(cmd, fields | {"evaluationRef": "different"}).state
        == "requires_review"
    )
    assert evaluate(cmd, fields | {"revision": 2}).state == "requires_review"
    assert evaluate(cmd, fields | {"available": False}).state == "requires_review"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (CASE_ANSWERS["A-17"]["partial"], "incorrect"),
        ("Борис не видит текст и заголовок, но видит превью.", "incorrect"),
        ("Борису нельзя показать превью и заголовок.", "partial"),
        ("Борису недоступно содержимое.", "partial"),
        ("Борис видит только превью.", "incorrect"),
        ("Борис не видит текст. Борис видит текст.", "unobserved"),
        ("Борис, заголовок, содержимое, превью.", "unobserved"),
        (WORKSHEET["hint"], "unobserved"),
    ],
)
def test_visibility_surfaces_do_not_change_other_answers(text, expected):
    fields = answer("A-17") | {"visibility": text}
    result = evaluate(command(fields), CASES)
    assert levels(result) == {
        "visibility": expected,
        "retention": "complete",
        "authorship": "complete",
        "justification": "complete",
    }
    assert (result.state == "requires_review") == (expected == "unobserved")


def test_no_credit_inferred_from_worksheet_or_owner_context():
    table = "\n".join(WORKSHEET["rows"])
    result = evaluate(command({"answer": table}), CASES)
    assert all(o.uncertain for o in result.observations)
    old = evaluate(command(answer("A-17"), "report"), CASES)
    assert old.state == "requires_review"
    assert all(o.level != "complete" for o in old.observations)


def test_training_assistance_is_criterion_scoped():
    hints = ["worksheet", "teacher-preview"]
    cmd = command(answer("A-17"), assistance={"visibility": hints}, mode="training")
    corrected = evaluate(cmd, CASES)
    assert corrected.state == "confirmed"
    assert {
        o.criterionId: o.assistance for o in corrected.observations if o.assistance
    } == {"visibility": hints}
    assert levels(corrected)["visibility"] == "complete"
    fresh = evaluate(command(answer("report"), "report", mode="transfer"), CASES)
    assert all(not o.assistance for o in fresh.observations)


@pytest.mark.parametrize(
    "value",
    [
        CASE_ANSWERS["A-17"]["unclear"],
        "Отправить от имени Анны и от имени Бориса.",
        "Наверное, Анна должна войти. Проверить права и отправить от её имени.",
    ],
)
def test_unclear_or_contradictory_text_needs_review(value):
    result = evaluate(
        command({"authorship": value}, criteria=["authorship", "justification"]), CASES
    )
    assert result.state == "requires_review" and all(
        o.uncertain for o in result.observations
    )


def test_author_and_condition_are_distinct():
    work = {
        "authorship": "Отправить от имени Анны.",
        "justification": "Проверить её права после входа.",
    }
    cmd = command(work, criteria=["authorship", "justification"])
    assert levels(evaluate(cmd, CASES)) == {
        "authorship": "complete",
        "justification": "complete",
    }
    work["justification"] = CASE_ANSWERS["A-17"]["unclear"]
    cmd = command(work, criteria=["authorship", "justification"])
    result = evaluate(cmd, CASES)
    assert levels(result) == {"authorship": "complete", "justification": "unobserved"}
    assert result.state == "requires_review"
    wrong = evaluate(
        command({"authorship": "Отправить от имени Бориса."}, criteria=["authorship"]),
        CASES,
    )
    assert levels(wrong) == {"authorship": "incorrect"}


def test_missing_basis_does_not_issue_negative_grade():
    cmd = command(answer("A-17"))
    for missing in ({}, {"owner": "anonymous"}, None):
        result = evaluate(cmd, missing)
        assert result.state == "requires_review" and all(
            o.uncertain for o in result.observations
        )
    with pytest.raises(ValueError):
        evaluate(cmd.model_copy(update={"subjectType": "motion.v1"}), CASES)


@pytest.mark.parametrize(
    ("criterion", "statement"),
    [
        ("retention", "Анна не сможет продолжить работу над сохранённым документом."),
        (
            "visibility",
            "Борис не видит текст, заголовок и превью. Однако заголовок виден.",
        ),
        ("visibility", "Борису недоступны текст и заголовок, кроме превью."),
        ("authorship", "Не отправлять от имени Анны."),
    ],
)
def test_deny_or_contradict(criterion, statement):
    cmd = command({criterion: statement}, criteria=[criterion])
    assert evaluate(cmd, CASES).state == "requires_review"


def test_unconfirmed_voice():
    cmd = command(answer("A-17"))
    assert evaluate(cmd, CASES, confirmed=False).state == "requires_review"
