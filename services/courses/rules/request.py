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


def reveals_request(text):
    # A worked request (even for another item) discloses the reusable stem.
    text = re.sub(r"(?<![a-z])[‘’']|[‘’'](?![a-z])", " ", text.casefold())
    words = " ".join(re.findall(r"[a-z']+", text.replace("’", "'")))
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
            r"\b(?:sorry|actually|mean|wait|please repeat|help|stop|pause|cancel|quit|restart|continue|goodbye|hi|skip|explain|er+|um+)\b",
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


def reveals_fragment(activity: dict, text: str) -> bool:
    """Only published rules decide if optional material could solve an open task."""
    if reveals_request(text):
        return True
    words = set(re.findall(r"[a-z]+|[0-9]+", text.casefold()))
    n = activity["rule"]["quantity"]
    if n and (str(n) in words or _NUMBERS[n] in words):
        return True
    return any(
        set(item.casefold().split()) <= words for item in activity["rule"]["items"]
    )


def validates_criteria(activity, criteria):
    kinds = [criteria[g]["kind"] for g in activity["goals"]]
    expected = (
        {"polite-request", "quantity"}
        if activity["rule"]["quantity"]
        else {"polite-request"}
    )
    return len(kinds) == len(expected) and set(kinds) == expected


def distinct(activity, previous):
    rule = activity["rule"]
    return all(
        other["type"] == activity["type"]
        and not set(rule["items"]).intersection(other["rule"]["items"])
        and (not rule["quantity"] or rule["quantity"] != other["rule"]["quantity"])
        for other in previous
    )


def discloses_material(activity, field, text, alternatives):
    # A vocabulary list shared by all alternatives is allowed. It must neither
    # single out the requested item nor give the quantity or the request stem.
    if not reveals_fragment(activity, text):
        return False
    if field != "source" or reveals_request(text):
        return True
    words = re.findall(r"[a-z]+|[0-9]+", text.casefold())
    if any(w.isdigit() or w in _NUMBERS for w in words):
        return True
    # Only accept a list with one entry per alternative. Merely mentioning
    # every item in prose can still single out one of them as the solution.
    normalized = text.casefold().strip().removesuffix(".")
    label, sep, entries = normalized.partition(":")
    if sep:
        if any(reveals_fragment(a, label) for a in alternatives):
            return True
    else:
        entries = re.sub(
            r"^(?:[a-z]+ ){1,3}(?:can provide|offers|serves|has) (?:extra )?",
            "",
            normalized,
        )
    items = re.split(
        r"\s*(?:[,;]\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)\s*", entries.strip()
    )
    return len(items) != len(alternatives) or not all(
        set(a["rule"]["items"]).intersection(items) for a in alternatives
    )
