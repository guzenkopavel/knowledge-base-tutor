"""Suggest an interval spelling for explicit learner review.

This bounded grammar is never used to score a response. Unmatched or ambiguous
speech remains available for manual editing in its original form.
"""
import re
from fractions import Fraction

_WORDS = {
    "ноль": 0, "нуля": 0, "один": 1, "одна": 1, "одну": 1, "одной": 1,
    "два": 2, "две": 2, "двух": 2, "три": 3, "трёх": 3, "трех": 3,
    "четыре": 4, "четырёх": 4, "четырех": 4, "пять": 5, "пяти": 5,
    "шесть": 6, "шести": 6, "семь": 7, "семи": 7, "восемь": 8, "восьми": 8,
    "девять": 9, "девяти": 9, "десять": 10, "десяти": 10,
    "одиннадцать": 11, "одиннадцати": 11, "двенадцать": 12, "двенадцати": 12,
    "тринадцать": 13, "тринадцати": 13, "четырнадцать": 14, "четырнадцати": 14,
    "пятнадцать": 15, "пятнадцати": 15, "шестнадцать": 16, "шестнадцати": 16,
    "семнадцать": 17, "семнадцати": 17, "восемнадцать": 18, "восемнадцати": 18,
    "девятнадцать": 19, "девятнадцати": 19, "двадцать": 20, "двадцати": 20,
    "тридцать": 30, "тридцати": 30, "сорок": 40, "сорока": 40,
    "пятьдесят": 50, "пятидесяти": 50, "шестьдесят": 60, "шестидесяти": 60,
    "семьдесят": 70, "семидесяти": 70, "восемьдесят": 80, "восьмидесяти": 80,
    "девяносто": 90, "девяноста": 90,
}
_WORD = "(?:" + "|".join(sorted(_WORDS, key=len, reverse=True)) + ")"
_NUMBER = rf"(?:[0-9]{{1,3}}(?:[.,][0-9]{{1,3}})?|{_WORD}(?:\s+{_WORD})?)"
_SECOND = r"(?:секунда|секунду|секунды|секунд|с)"
_PATTERNS = (
    rf"остановка началась в (?P<a>{_NUMBER}) {_SECOND} и закончилась в (?P<b>{_NUMBER}) {_SECOND}",
    rf"с (?P<a>{_NUMBER})(?: {_SECOND})? до (?P<b>{_NUMBER}) {_SECOND}",
)


def _number(value):
    if value[0].isdigit():
        return value.replace(",", ".")
    words = value.split()
    numbers = [_WORDS[w] for w in words]
    if len(numbers) == 1:
        return str(numbers[0])
    if len(numbers) == 2 and numbers[0] >= 20 and 0 < numbers[1] < 10:
        return str(sum(numbers))
    return None


def interval_candidate(text):
    """Return a suggested spelling only when both bounds and seconds are explicit."""
    if not isinstance(text, str) or len(text) > 240:
        return None
    normalized = " ".join(text.casefold().strip().split()).removesuffix(".")
    for pattern in _PATTERNS:
        match = re.fullmatch(pattern, normalized)
        if not match:
            continue
        a, b = (_number(match[k]) for k in ("a", "b"))
        if a is None or b is None or Fraction(a) >= Fraction(b):
            return None
        return f"{a.replace('.', ',')}–{b.replace('.', ',')} с"
    return None


def distance_candidate(text, *, require_label=False):
    """Spell an explicitly stated distance for review, without inferring units."""
    if not isinstance(text, str) or len(text) > 240:
        return None
    normalized = " ".join(text.casefold().strip().split()).removesuffix(".")
    match = re.fullmatch(
        rf"(?P<label>(?:путь (?:равен |составил )?|весь путь составил ))?"
        rf"(?P<value>{_NUMBER}) (?:м|метр|метра|метров)",
        normalized,
    )
    if not match or (require_label and not match["label"]):
        return None
    value = _number(match["value"])
    if value is None:
        return None
    return f"{value.replace('.', ',')} м"
