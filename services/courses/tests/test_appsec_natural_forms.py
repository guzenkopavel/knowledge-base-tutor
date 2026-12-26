"""Natural formulations remain bounded by the published AppSec criteria."""

import pytest

from services.courses.learning.appsec import evaluate, reviewable_unobserved
from services.courses.tests.test_appsec_learning import command, levels

CASE = {"variantId": "homework", "revision": 1, "owner": "Нина", "other": "Олег",
        "evaluationRef": "rubric"}


def score(work):
    return levels(evaluate(command(work, "homework", criteria=list(work)), CASE))


def test_explicit_attribution_and_network_permission_are_recognized():
    result = score({
        "authorship": "Отложенное действие принадлежит Нине. Смена пользователя не делает Олега автором.",
        "justification": "При восстановлении сети отправку нужно проверять по исходному владельцу "
                         "и его действующим правам. Пока права не подтверждены, отправку не выполнять.",
        "visibility": "Под учётной записью Олега проверю список, заголовок, предпросмотр и прямую ссылку. "
                      "Содержимое Нины ему недоступно.",
    })
    assert result == {"authorship": "complete", "justification": "complete", "visibility": "partial"}


@pytest.mark.parametrize(("statement", "level"), [
    ("Отложенное действие принадлежит Олегу.", "incorrect"),
    ("Отложенное действие не принадлежит Нине.", "unobserved"),
    ("Отложенное действие принадлежит Нине, но отправить от имени Олега.", "unobserved"),
    ("Отложенное действие принадлежит Нине?", "unobserved"),
    ("Отправить от имени Олега.", "incorrect"),
])
def test_attribution_requires_unambiguous_owner(statement, level):
    assert score({"authorship": statement}) == {"authorship": level}


def test_visibility_requires_outcomes_for_all_surfaces():
    assert score({"visibility": "Олег проверяет заголовок, превью и содержимое. "
                                "Содержимое Нины ему недоступно."}) == {"visibility": "partial"}
    assert score({"visibility": "Олег не видит заголовок, превью и содержимое."}) == {"visibility": "complete"}
    assert score({"visibility": "Олег не видит текст, заголовок и превью. Однако заголовок виден."}) == {
        "visibility": "unobserved"}


def test_permission_check_is_required_for_network_return():
    author = "Отложенное действие принадлежит Нине."
    assert score({"authorship": author, "justification":
        "При восстановлении сети отправить от имени Нины, не проверяя её права."})["justification"] != "complete"
    assert score({"authorship": author, "justification":
        "При восстановлении сети отправить от имени Нины, если её права действуют."})["justification"] == "complete"


def test_new_unobserved_findings_have_subject_codes_independent_of_language():
    result = evaluate(command({"authorship": "Не знаю."}, "homework", criteria=["authorship"]), CASE)
    # An explicit uncertainty is not a parser miss eligible for legacy review.
    assert not reviewable_unobserved("authorship", result.observations[0].model_dump())
    result = evaluate(command({"authorship": "Текст документа."}, "homework",
                              criteria=["authorship"]), CASE)
    finding = result.observations[0].model_dump()
    assert finding["reasonCode"] == "appsec.v1:authorship-unresolved"
    assert reviewable_unobserved("authorship", finding | {"reason": "Localized"})
    assert not reviewable_unobserved("visibility", finding)
