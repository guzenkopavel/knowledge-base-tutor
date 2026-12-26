"""Check explicit scope claims against the reviewed motion task.

The teacher authors the question. These checks reject explicit contradictory
intervals; they cannot establish arbitrary natural-language equivalence.
"""

import re
from decimal import Decimal, InvalidOperation
from itertools import pairwise

_NUMBER = r"\d+(?:[.,]\d+)?"
_INTERVAL = re.compile(
    rf"(?:\b(?:с|от|from)\s+({_NUMBER})\s*(?:с|s|сек\.?|seconds?)?\s*(?:до|to|по|[-–—])\s*({_NUMBER})"
    rf"|\b({_NUMBER})\s*[-–—]\s*({_NUMBER})\s*(?:с\b|s\b|сек\b|seconds?\b))", re.IGNORECASE)
_STOP_ONLY = re.compile(
    r"(?:за|во\s+время|в\s+течение|на\s+участке|в\s+период)\s+"
    r"(?:время|времени)?\s*(?:остановки|стоянки|покоя|неподвижности)|"
    r"(?:during|while|over)\s+(?:the\s+)?(?:stop|rest|stationary(?:\s+period)?)\b", re.IGNORECASE)
_FULL = re.compile(
    r"\b(?:полный|общий|весь)\s+(?:путь|пройденный\s+путь)|"
    r"\b(?:за|на\s+протяжении)\s+(?:всё|все|весь|всего|целый|целое)\s+"
    r"(?:время|период|интервал|промежуток|движение|наблюдение)|"
    r"\bот\s+начала\s+до\s+конца\b|"
    r"\b(?:total\s+(?:distance|displacement)|(?:whole|entire|full)\s+"
    r"(?:time|duration|interval|period|journey)|from\s+start\s+to\s+finish)\b", re.IGNORECASE)
_PARTIAL = re.compile(
    r"\b(?:за|в|на|в\s+течение)\s+(?:(?:перв\w*|втор\w*|треть\w*|последн\w*|"
    r"начальн\w*|отдельн\w*|одн\w*|\d+(?:[-‑]?[йяю])?)\s+(?:\d+\s+)?)(?:секунд\w*|участ\w*|отрез\w*|"
    r"интервал\w*|период\w*)|"
    r"\b(?:first|last|second|third|one|a\s+single)\s+(?:second|segment|interval|period)\b", re.IGNORECASE)
_UNSUPPORTED_RANGE = re.compile(
    r"\b(?:между|between)\b|\b(?:с|от|до|from|until)\s+\d+[-‑]?[йяю]\b|"
    r"\b(?:до|после|перед)\s+(?:остановк\w*|поко\w*)|"
    r"\b(?:before|after)\s+(?:the\s+)?(?:stop|rest)\b", re.IGNORECASE)
_DURATION_REQUEST = re.compile(
    r"\b(?:сколько\s+(?:времени|секунд)|(?:какое|сколько)\s+(?:(?:время|времени)\s+)?"
    r"(?:это\s+)?(?:длится|длилась|длился|длилось|продолжалась|продолжался)|"
    r"(?:длительность|продолжительность)\s+(?:остановки|покоя)|"
    r"how\s+long\s+(?:did|does|was|is|were|the|it)|"
    r"(?:duration|length)\s+of\s+(?:the\s+)?stop)\b", re.IGNORECASE)
_ACTION_FIELDS = {
    "stop": r"(?:интервал\w*\s+покоя|время\s+покоя|остановк\w*|stationary\s+intervals?|stop\s+times?)",
    "distance": r"(?:путь|пройденн\w*\s+расстояни\w*|distance|path\s+length)",
    "displacement": r"(?:перемещени\w*|displacement)",
    "mean-speed": r"(?:средн\w*\s+(?:путев\w*\s+)?скорост\w*|(?:average|mean)\s+speed)",
    "velocity": r"(?:проекци\w*\s+скорост\w*|скорост\w*\s+на\s+кажд\w*\s+участ\w*|velocity|slope)",
}
_ASK_ACTION = re.compile(
    r"\b(?:укаж\w*|назов\w*|найд\w*|вычисл\w*|определ\w*|сколько|како\w*|"
    r"find|calculate|determine|state|name|what|give)\b", re.IGNORECASE)

# A standalone stop-reading question must not supply the rule it assesses.
# Match explicit statements/instructions about the method, not ordinary
# references to the graph or the learner's requested interval.
_STOP_METHOD = re.compile(
    r"(?:что\s+означает|как\s+понимать)\s+горизонтальн\w*\s+(?:участ\w*|отрез\w*)"
    r"[^.!?\n]{0,120}(?:поко[йяе]\w*|остановк\w*)|"
    r"(?:what\s+does|explain\s+what)\s+(?:a\s+|the\s+)?(?:horizontal|flat)\s+"
    r"(?:segment|section|part)\b[^.!?\n]{0,120}(?:rest|stop|stationary)\b|"
    r"(?:время|интервал\w*|участ\w*)\s+(?:покоя|остановки)\s+(?:означает|соответствует|это|—|равн\w*)"
    r".{0,70}(?:горизонтальн\w*|неизменн\w*|постоянн\w*)|"
    r"(?:горизонтальн\w*\s+(?:участ\w*|отрез\w*)|(?:неизменн\w*|постоянн\w*)\s+координат\w*)"
    r".{0,50}(?:означа\w*|соответств\w*|покоя|остановк\w*)|"
    r"(?:ищите|найдите|выберите|смотрите|используйте)\s+(?:на графике\s+)?горизонтальн\w*\s+"
    r"(?:участ\w*|отрез\w*)|"
    r"(?:stop|rest|stationary)\s+(?:time|interval\w*|means|occurs)\b.{0,55}"
    r"(?:horizontal|flat|constant\s+position)|"
    r"(?:horizontal|flat)\s+(?:segments?|sections?|parts?)\b.{0,45}(?:mean|indicate|represent)\s+"
    r"(?:rest|a\s+stop|stationary)|"
    r"(?:look\s+for|find|select|use)\s+(?:the\s+)?(?:horizontal|flat)\s+(?:segments?|sections?|parts?)",
    re.IGNORECASE)


def stop_method_spans(text):
    """Return sentence spans explicitly revealing how to read a stop.

    Callers must first establish that the displayed task assesses motion stops.
    The offsets refer to the unmodified public text.
    """
    if not isinstance(text, str):
        return []
    spans = set()
    for match in _STOP_METHOD.finditer(text):
        left = max((text.rfind(c, 0, match.start()) for c in ".!?\n"), default=-1) + 1
        right = next((i + 1 for i in range(match.end(), len(text)) if text[i] in ".!?\n"), len(text))
        while left < right and text[left].isspace():
            left += 1
        spans.add((left, right))
    return sorted(spans)


def _extra_motion_request(field, text):
    key = field.get("id")
    if key == "stop" and _DURATION_REQUEST.search(text):
        return True
    # Check explicit additional requested quantities in a separate clause.
    # Mere references to a quantity in an explanation remain permissible.
    if key not in _ACTION_FIELDS:
        return False
    for clause in re.split(r"[;.!?]|\s+(?:и|and)\s+", text, flags=re.IGNORECASE):
        action = _ASK_ACTION.search(clause)
        if not action:
            continue
        tail = clause[action.end():]
        for other, pattern in _ACTION_FIELDS.items():
            if other != key and re.search(rf"\b{pattern}\b", tail, re.IGNORECASE):
                # "время остановки" and "путь" are distinct requested outputs.
                return True
    return False


def incompatibility(field, question, data):
    """Return a bounded reason code without retaining the question text."""
    scope = field.get("scope")
    text = question.get("question", "")
    if not isinstance(text, str):
        return "invalid_question"
    if scope and scope.get("kind") == "full" and _STOP_ONLY.search(text):
        return "stop_interval"
    if scope and scope.get("kind") == "stops" and _STOP_METHOD.search(text):
        return "method_hint"
    if field.get("id") == "stop" and _DURATION_REQUEST.search(text):
        return "extra_duration"
    if _extra_motion_request(field, text):
        return "extra_action"
    if scope is None:
        return None if "scope" not in question or question["scope"] == "unspecified" else "scope_mismatch"
    if question.get("scope") != scope.get("kind"):
        return "scope_mismatch"
    if scope["kind"] != "full":
        return None
    if _PARTIAL.search(text) or _UNSUPPORTED_RANGE.search(text):
        return "partial_interval"
    if not isinstance(data, dict) or not isinstance(data.get("t"), list) or len(data["t"]) < 2:
        return "missing_time_data"
    try:
        start, end = (Decimal(str(data["t"][i])) for i in (0, -1))
        intervals = list(_INTERVAL.finditer(text))
        if not intervals and not _FULL.search(text):
            return "missing_full_interval"
        for match in intervals:
            a, b = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
            if (Decimal(a.replace(",", ".")), Decimal(b.replace(",", "."))) != (start, end):
                return "partial_interval"
    except (InvalidOperation, ValueError, TypeError):
        return "invalid_time_data"
    return None


def compatible(field, question, data):
    return incompatibility(field, question, data) is None


def explicit_full_scope(field, question, data, language):
    """Add the pinned full time span to an otherwise unbounded field question.

    The returned text is the actual public question, including its scope. The
    caller must validate it normally before issuing it. Contradictions and
    unrecognized requests are left unchanged for the ordinary validator.
    """
    text = question.get("question")
    pattern = _ACTION_FIELDS.get(field.get("id"))
    if (language not in {"ru", "en"} or not pattern or not isinstance(text, str)
            or not 3 <= len(text) <= 260 or text != text.strip()
            or "\n" in text or "\r" in text
            or incompatibility(field, question, data) != "missing_full_interval"
            or not re.search(rf"\b{pattern}\b", text, re.IGNORECASE)
            or not (_ASK_ACTION.search(text) or re.search(
                r"\b(?:чему\s+рав\w*|какова|каковы|how\s+much|how\s+far)\b", text, re.IGNORECASE))
            or re.search(r"\d|\b(?:только|лишь|после|перед|за|в\s+течение|"
                         r"only|after|before|between|during|over|for)\b",
                         text, re.IGNORECASE)
            or not isinstance(data, dict) or data.get("kind") != "motion.linear"
            or data.get("units") != ["s", "m"]):
        return question
    times = data.get("t")
    if (not isinstance(times, list) or not 2 <= len(times) <= 100
            or any(type(t) not in (int, float) or not -1e6 <= t <= 1e6 for t in times)
            or any(a >= b for a, b in pairwise(times))):
        return question
    start, end = (format(Decimal(str(t)), "f") for t in (times[0], times[-1]))
    if len(start) > 24 or len(end) > 24:
        return question
    prefix = (f"За весь интервал от {start} до {end} с: " if language == "ru"
              else f"Over the full interval from {start} s to {end} s: ")
    return {**question, "question": prefix + text} if len(prefix + text) <= 320 else question
