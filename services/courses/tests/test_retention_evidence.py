"""Persistence evidence is distinct from access and authorship evidence."""

import pytest

from services.courses.learning.appsec import Pair, _names, _normal, _retention

PAIR = Pair(_names(["Ирина"]), _names(["Павел"]))


@pytest.mark.parametrize(("text", "level"), [
    (("Когда Ирина снова войдёт, нужно открыть её документ и сравнить содержимое "
      "с тем, что она создала без сети."), "complete"),
    ("После повторного входа Ирина открывает свой документ и сверяет его с исходным.", "complete"),
    ("Когда Ирина снова войдёт, не нужно открывать её документ и сравнивать его с исходным.", "unobserved"),
    ("Когда Ирина снова войдёт, Павел открывает документ и сравнивает его с исходным.", "unobserved"),
    ("Ирина видит заголовок документа после входа.", "unobserved"),
    ("Ирина открывает документ и сравнивает его с исходным.", "unobserved"),
    ("Павел снова входит и открывает документ, чтобы сравнить его с исходным.", "unobserved"),
    ("Ирина не сможет продолжить работу над сохранённым документом.", "unobserved"),
    ("Ирина сохраняет документ, но после входа не нужно открывать его.", "unobserved"),
    ("Ирина сохраняет документ. Павел после входа открывает свой документ.", "partial"),
    ("Ирина видит заголовок, а Павел открывает документ.", "unobserved"),
])
def test_retention_requires_owner_return_and_original_comparison(text, level):
    assert _retention(_normal(text), PAIR).level == level
