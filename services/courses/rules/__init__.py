"""Versioned request.v1 checker. No model, fixture or persistence dependency."""

import re

WRONG_ITEM = "Проверь, о каком предмете нужно попросить."
_NUMBERS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
]
_REQUEST = re.compile(
    r"(?:(?:hello|hi|excuse me) )?(?:please )?"
    r"(?:(?:can|could|may|might) (?:i|we) (?:please )?(?:have|get|order)|"
    r"(?:could|can|would) you (?:please )?(?:bring|give|get)(?: me| us)?|"
    r"(?:i'd|i would|we'd|we would) like|is it possible to (?:get|have)) "
)
_NOUN = re.compile(
    r"(?:(?P<number>one|two|three|four|five|six|seven|eight|nine|ten|[0-9]{1,3}) |"
    r"(?:a|an|some|the) )?(?:(?:cup|glass|bottle|pot) of )?(?:extra |more )?"
    r"(?P<item>[a-z]+(?: [a-z]+)*)"
)
_UNCERTAIN = re.compile(r"\b(?:not|no|and|or|but|don't|never|without|instead)\b")


def _parse(text: str, items: list[str]):
    text = " ".join(
        re.sub(r"[.?!]+(?=\s+please[.?! ]*$)", " ", text.lower())
        .replace("’", "'")
        .replace(",", " ")
        .strip(" .?!")
        .split()
    )
    text = text.removesuffix(" thank you").removesuffix(" thanks")
    polite = bool(_REQUEST.match(text))
    noun = _REQUEST.sub("", text, count=1).removesuffix(" please")
    match = _NOUN.fullmatch(noun)
    if not match or _UNCERTAIN.search(text):
        return None
    item = match["item"]
    if item not in items and (" " in item or not polite):
        return None
    number = match["number"]
    if number:
        number = int(number) if number.isdigit() else _NUMBERS.index(number)
    return polite, item in items, number


def evaluate(
    activity: dict, text: str, assisted: bool = False, criteria: dict | None = None
) -> dict:
    rule = activity["rule"]
    parsed = _parse(text, rule["items"])
    outcomes = {}
    reasons = []
    for goal in activity["goals"]:
        kind = criteria[goal]["kind"] if criteria is not None else goal
        if parsed is None:
            outcomes[goal] = "insufficient"
            continue
        polite, correct_item, count = parsed
        if not correct_item:
            met, reason = False, WRONG_ITEM
        elif kind == "polite-request":
            met = polite
            reason = (
                "Предмет и вежливая просьба верны."
                if met
                else "Предмет верный. Добавь вежливую просьбу."
            )
        elif kind == "quantity":
            met = count == rule["quantity"]
            reason = (
                "Количество верное."
                if met
                else "Проверь количество и укажи число явно."
            )
        else:
            raise ValueError("Unsupported criterion")
        outcomes[goal] = "met" if met else "retry"
        if reason not in reasons:
            reasons.append(reason)
    if not reasons:
        reasons.append("Недостаточно данных. Сформулируй просьбу иначе.")
    if assisted:
        reasons.append(
            "Это тренировка с подсказкой. Попробуй новое задание самостоятельно."
        )
    return {
        "criteria": outcomes,
        "credit": [g for g, v in outcomes.items() if v == "met" and not assisted],
        "reason": " ".join(reasons),
    }


def next_activity(lesson: dict, current_id: str, excluded) -> dict | None:
    """Rotate after a failed attempt. Exclusions include all disclosed variants."""
    activities = lesson["activities"]
    start = next(i for i, a in enumerate(activities) if a["id"] == current_id) + 1
    return next(
        (a for a in activities[start:] + activities[:start] if a["id"] not in excluded),
        None,
    )


def decide_followup(manifest, lesson, task, excluded, credit, now):
    """A1 v1 requires all criteria in one attempt, with no disclosed variant."""
    from datetime import timedelta

    if set(credit) == set(task["goals"]):
        following = next(
            (l for l in manifest["lessons"] if l["id"] == lesson["next"]), None
        )
        candidate = following["activities"][0] if following else None
    else:
        candidate = next_activity(lesson, task["id"], excluded)
    due = {
        goal: (now + timedelta(days=3 if goal in credit else 1)).isoformat()
        for goal in task["goals"]
    }
    return (candidate["id"] if candidate else None), due


def after_review(lesson, excluded):
    """Return to the first independent variant in the affected lesson."""
    return next(
        (task["id"] for task in lesson["activities"] if task["id"] not in excluded),
        None,
    )


def reveals_request(text):
    # A worked request (even for another item) discloses the reusable stem.
    words = " ".join(re.findall(r"[a-z']+", text.lower().replace("’", "'")))
    # Interrogative service cues have a different subject/recipient.
    words = re.sub(
        r"^(?:what|which|how) (?:can|could|may) (?:i|we) (?:get|bring|give) you$",
        "",
        words,
    )
    return bool(_REQUEST.search(words + " "))


def request_intent(text: str) -> str:
    """Identify a request or an isolated noun phrase, without the answer key."""
    normalized = " ".join(
        re.sub(r"[.?!]+(?=\s+please[.?! ]*$)", " ", text.lower())
        .replace("’", "'")
        .replace(",", " ")
        .strip(" .?!")
        .split()
    )
    if (
        not normalized
        or _UNCERTAIN.search(normalized)
        or re.search(
            r"\b(?:sorry|actually|mean|wait|please repeat|help|stop|skip|explain|er+|um+)\b",
            normalized,
        )
        or len(re.findall(r"\b(?:" + "|".join(_NUMBERS) + r"|\d+)\b", normalized)) > 1
    ):
        return "clarify"
    polite = bool(_REQUEST.match(normalized))
    noun = _REQUEST.sub("", normalized, count=1).removesuffix(" please")
    match = _NOUN.fullmatch(noun)
    if not match or len(match["item"].split()) > 2:
        return "clarify"
    if len(match["item"]) < 2:
        return "clarify"
    if match["item"] in _NUMBERS or match["item"] in (
        "a",
        "an",
        "some",
        "the",
        "please",
        "it",
        "i",
        "yes",
        "hello",
        "thanks",
    ):
        return "clarify"
    if not polite and (
        text.strip().endswith("?") or (" " in match["item"] and not match["number"])
    ):
        return "clarify"
    return "answer"


INTENT_POLICIES = {"request.v1": request_intent}


def reveals_fragment(activity: dict, text: str) -> bool:
    """Only published rules decide if optional material could solve an open task."""
    if activity["type"] != "request.v1":
        return True
    if reveals_request(re.sub(r"(?<![a-z])[‘’']|[‘’'](?![a-z])", " ", text.casefold())):
        return True
    words = set(re.findall(r"[a-z]+|[0-9]+", text.casefold()))
    return any(
        set(item.casefold().split()) <= words for item in activity["rule"]["items"]
    )
