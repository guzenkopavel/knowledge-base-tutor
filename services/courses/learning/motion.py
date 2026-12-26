"""Piecewise linear motion. Accept exact fractions or rounding to requested precision."""

import re
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from .port import Binding, Command, Observation, Result

VALUE = r"[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:/\d+)?"
UNITS = {
    "м": "m",
    "метр": "m",
    "метра": "m",
    "метров": "m",
    "м/с": "m/s",
    "м/сек": "m/s",
    "метров в секунду": "m/s",
    "с": "s",
    "сек": "s",
    "секунды": "s",
    "секунд": "s",
}

# Reviewed answer form definitions. The unit is part of the issued field,
# never supplied by the client as answer metadata. Other forms require the
# learner to write the unit. Existing attempts retain their original form.
FORM_UNITS = {
    ("physics-9-new-F4-1-dt2-dt4", "F1-graph", 1): {"mean-speed": "м/с"},
}


def form_units(edition, variant, revision):
    return dict(FORM_UNITS.get((edition, variant, revision), {}))


def issued_units(context, variant, revision, subject, edition=None):
    form = context.get("answerForm")
    if not form:
        return {}
    if (subject != "motion.v1" or form.get("revision") != 1
            or (edition is not None and form.get("edition") != edition)
            or form.get("units") != form_units(form.get("edition"), variant, revision)):
        raise ValueError("invalid issued answer form")
    return form["units"]


def field_value(text, unit):
    """Apply a unit printed on an issued field only to a unitless number."""
    if not unit or not text.strip():
        return text
    try:
        _value, entered_unit = parse(text)
    except (ValueError, ZeroDivisionError):
        return text
    return text + " " + unit if not entered_unit else text


def clean(text):
    return text.lower().strip().replace("−", "-").replace("–", "—").rstrip(".")


def parse(text):
    found = re.fullmatch(rf"({VALUE})\s*(.*)", clean(text))
    if not found:
        raise ValueError
    unit = found[2].strip()
    return Fraction(found[1].replace(",", ".")), UNITS.get(unit, unit)


def model(points):
    t, x = points["t"], points["x"]
    if (
        len(t) != len(x)
        or len(t) < 2
        or any(type(v) not in {int, float} for v in [*t, *x])
    ):
        raise ValueError
    trajectory = [
        (Fraction(str(time)), Fraction(str(coordinate)))
        for time, coordinate in zip(t, x, strict=True)
    ]
    stops = []
    velocities = []
    length = Fraction()
    for i in range(1, len(trajectory)):
        start, left = trajectory[i - 1]
        end, right = trajectory[i]
        if end <= start:
            raise ValueError
        length += abs(right - left)
        velocities.append((right - left) / (end - start))
        if left == right:
            if stops and stops[-1][1] == start:
                stops[-1] = (stops[-1][0], end)
            else:
                stops.append((start, end))
    duration = trajectory[-1][0] - trajectory[0][0]
    return {
        "distance": length,
        "displacement": trajectory[-1][1] - trajectory[0][1],
        "stop": stops,
        "velocity": velocities,
        "mean-speed": length / duration,
        "endpoint": trajectory[-1][1],
    }


def number(value, expected, precision):
    if value == expected:
        return True
    exact = Decimal(expected.numerator) / Decimal(expected.denominator)
    return (
        Fraction(exact.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP))
        == value
    )


def interval(text):
    match = re.fullmatch(
        rf"(?:с\s+)?({VALUE})\s*(?:с|s)?\s*(?:до|по|—|\.\.|-)\s*({VALUE})\s*(с|s|секунд[ыу]?)?",
        clean(text),
    )
    if not match:
        raise ValueError
    return parse(match[1])[0], parse(match[2])[0], bool(match[3])


MISSING_UNIT_REASONS = frozenset({
    "Границы верны. Назови единицу времени.",
    "Число верно. Проверь единицу величины.",
})


def score(key, text, expected, precision):
    if not text.strip():
        return "unobserved", "Ответа по этому критерию пока нет."
    target = expected.get(key)
    if key == "stop":
        if not target and clean(text) in {"нет", "без остановок", "none"}:
            return "complete", "Горизонтальных участков нет."
        spans = [interval(s) for s in text.split(";")]
        if [(a, b) for a, b, _ in spans] != target:
            return (
                "incorrect",
                "Проверь, оставалась ли координата неизменной на всём интервале.",
            )
        if any(not unit for _, _, unit in spans):
            return "partial", "Границы верны. Назови единицу времени."
        return "complete", "Интервал совпадает с участком постоянной координаты."
    if key == "justification":
        words = clean(text)
        if re.fullmatch(
            r"(?:(?:проекция скорости|наклон|v|vx|vх)\s*(?:=|—|это)\s*)?"
            r"(?:[δ∆]x\s*/\s*[δ∆]t|(?:я )?(?:делю )?изменение координаты (?:делю |делим |разделить )?на (?:интервал времени|время участка|время|длительность участка)|"
            r"change in position divided by (?:elapsed )?time)",
            words,
        ):
            return (
                "complete",
                "Объяснена связь изменения координаты с длительностью участка.",
            )
        if (len(words) <= 600
                and re.search(r"горизонтальн\w*\s+оси\s+[^.!?]{0,35}врем", words)
                and re.search(r"вертикальн\w*\s+(?:оси\s+)?[^.!?]{0,35}координат", words)
                and re.search(r"наклон\w*", words)
                and not re.search(r"\b(?:не|нет|нельзя|вместо)\b", words)):
            return ("partial", ("Оси и наклоны названы. Уточни, как из изменения "
                    "координаты и длительности участка получаешь наклон."))
        raise ValueError
    if key == "velocity":
        if ":" in text:
            entries = [s.strip() for s in text.split(";")]
            times = expected["_times"]
            if len(entries) != len(target):
                return "partial", "Укажи интервал времени и проекцию для каждого участка."
            details = []
            count = 0
            for index, entry in enumerate(entries):
                match = re.fullmatch(r"(.+?):\s*(.+)", entry)
                if not match:
                    raise ValueError
                start, end, time_unit = interval(match[1])
                value, unit = parse(match[2])
                same_interval = (start, end) == (times[index], times[index + 1])
                same_value = number(value, target[index], precision)
                if not same_interval:
                    note = "проверь границы интервала"
                elif not time_unit or unit != "m/s":
                    note = "проверь единицы времени и скорости"
                elif not same_value:
                    note = "проверь знак и наклон"
                else:
                    note = "верно"
                    count += 1
                details.append(f"{index + 1} — {note}")
            return ("complete" if count == len(target) else "partial" if count else "incorrect"), ", ".join(details)
        values = [parse(s) for s in re.split(r";|,\s+", text)]
        if len(values) != len(target):
            return (
                "partial",
                "Укажи проекцию отдельно для каждого участка через точку с запятой.",
            )
        details = []
        for index, ((value, unit), answer) in enumerate(
            zip(values, target, strict=True), 1
        ):
            compatible = (unit or values[-1][1]) == "m/s"
            correct = number(value, answer, precision)
            details.append(
                f"{index} — "
                + (
                    "верно"
                    if correct and compatible
                    else "проверь единицы"
                    if correct
                    else "проверь знак и наклон"
                )
            )
        count = sum(note.endswith("верно") for note in details)
        return (
            "complete" if count == len(values) else "partial" if count else "incorrect"
        ), ", ".join(details)
    if key not in {"distance", "displacement", "mean-speed"}:
        raise ValueError
    value, unit = parse(text)
    if not number(value, target, precision):
        if key == "distance" and value in {
            expected["endpoint"],
            expected["displacement"],
        }:
            return (
                "incorrect",
                "Отличай конечную координату и перемещение от суммы длин всех участков.",
            )
        if key == "mean-speed":
            return (
                "incorrect",
                "Какой интервал времени взят для деления? Учти и время покоя.",
            )
        return "incorrect", "Проверь знак, начало отсчёта и длины участков."
    if unit != ("m/s" if key == "mean-speed" else "m"):
        return "partial", "Число верно. Проверь единицу величины."
    return "complete", "Значение, точность и единица согласованы с условием."


def evaluate(command: Command, points: dict, *, precision=2, confirmed=True) -> Result:
    observations = []
    try:
        if (
            not confirmed
            or command.subjectType != "motion.v1"
            or not 0 <= precision <= 6
        ):
            raise ValueError
        expected = {**model(points), "_times": [Fraction(str(t)) for t in points["t"]]}
    except (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError):
        state = "requires_review"
        reason = "Нужно уточнить условие или запись ответа перед оценкой."
    else:
        state = "confirmed"
        reason = "Проверка по участкам движения."
        for criterion in command.attempt.criteria:
            key = criterion.criterionId
            try:
                level, note = score(key, command.work.get(key, ""), expected, precision)
                uncertain = False
            except (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError):
                level, note, uncertain = "unobserved", "Нужно уточнить запись этой части.", True
                state = "requires_review"
            observations.append(
                Observation(**criterion.model_dump(), part=key, level=level,
                            reason=note, uncertain=uncertain)
            )
    return Result(
        **{k: getattr(command, k) for k in Binding.model_fields},
        schemaVersion="2",
        operationId=command.operationId,
        submissionId=command.submissionId,
        state=state,
        observations=observations,
        reason=reason,
    )
