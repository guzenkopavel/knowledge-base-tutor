"""Private factual checks for motion cards, independent of the teacher's choice."""

import re

from ...learning.motion import model
from .guard import GuardDenied

_NUMERIC = {"stop", "distance", "displacement", "mean-speed", "velocity", "justification"}
_NUMBER = r"[+−-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:/\d+)?"
_LABELS = {
    "distance": r"(?:пройденный\s+путь|путь|(?:total\s+)?distance)",
    "displacement": r"(?:перемещение|displacement)",
    "mean-speed": r"(?:средняя\s+(?:путевая\s+)?скорость|average\s+speed|mean\s+speed)",
    "velocity": r"(?:наклон(?:\s+графика)?|проекция\s+скорости|скорость|slope|velocity)",
}
_UNIT = r"(?:м\s*/\s*с|m\s*/\s*s|метр(?:а|ов)?|met(?:er|re)s?|м\b|m\b)"


def facts(material):
    """Return canonical values only for supported, explicitly scoped fields."""
    if not material or material.get("kind") != "motion.linear":
        return {}
    try:
        fields = [f for f in material["fields"] if f["id"] in _NUMERIC]
        if not fields:
            return {}
        values = model(material["data"])
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
        raise GuardDenied("invalid_motion_reference") from exc
    result = {}
    for field in fields:
        key = field["id"]
        if key == "justification":
            result[key] = "v_x=Δx/Δt; S=Σ|Δx|; v_avg=S/Δt"
            continue
        value = values[key]
        if key == "stop":
            result[key] = "; ".join(f"{a}–{b} s" for a, b in value) or "none"
        elif key == "velocity":
            result[key] = "; ".join(f"{v} m/s" for v in value)
        else:
            unit = "m/s" if key == "mean-speed" else "m"
            result[key] = f"{value} {unit}"
    return result


def validate_questions(questions, references):
    """Reject explicit answer assertions, including in another field's question."""
    stop = references.get("stop")
    for q in questions:
        text = q["question"]
        for span in stop.split("; ") if stop and stop != "none" else ():
            a, b = span.removesuffix(" s").split("–")
            pattern = (rf"(?<![\d/]){re.escape(a)}\s*(?:с|s|сек\.?|seconds?)?\s*"
                       rf"(?:до|to|по|[-–—])\s*{re.escape(b)}(?![\d/])")
            if re.search(pattern, text, re.IGNORECASE):
                return False
        for key, label in _LABELS.items():
            if key not in references:
                continue
            # A bare time bound or a unit in a field heading is not an answer.
            pattern = (rf"{label}\s*(?:равен|равна|равно|составляет|составил|is|equals|=|:)\s*"
                       rf"({_NUMBER})\s*({_UNIT})")
            if re.search(pattern, text, re.IGNORECASE):
                return False
        if stop and re.search(
            rf"(?:стояло|было\s+неподвижно|остановилось|was\s+stationary|stopped)\s+"
            rf"(?:с|от|from)\s*{_NUMBER}\s*(?:с|s)?\s*(?:до|to|по)\s*{_NUMBER}",
            text, re.IGNORECASE,
        ):
            return False
    return True
