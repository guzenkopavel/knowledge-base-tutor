"""Limit private qualitative keys to the issued criteria."""

import re

_AUTOMATIC_REQUIREMENT = re.compile(
    r"(?:долж\w*|обязан\w*|необходим\w*|требу\w*)[^.!?\n]{0,60}автоматическ\w*|"
    r"автоматическ\w*[^.!?\n]{0,50}(?:обязател\w*|требу\w*)|"
    r"(?:must|shall|required? to|requires?)\s+[^.!?\n]{0,50}automatic\w*|"
    r"(?:система|приложение|сервис|программа)\s+автоматически\s+"
    r"(?:провер\w*|подтверж\w*|определ\w*|свер\w*|контрол\w*)|"
    r"(?:system|service|application|software)\s+automatically\s+"
    r"(?:check\w*|verif\w*|validat\w*|detect\w*|confirm\w*)",
    re.IGNORECASE,
)
_OPTIONAL = re.compile(
    r"может|могут|например|к примеру|возможн\w*\s+(?:вариант|решени|способ)|"
    r"may\b|can\b|could\b|for example|e\.g\.|optional\w*|one (?:option|approach)",
    re.IGNORECASE,
)


def compatible_text(material, text):
    """Reject unsupported mandatory automation, while allowing explicit examples."""
    if not isinstance(text, str):
        return False
    fields = material["fields"]
    if fields and all(re.search(r"автоматическ|automatic", f["title"], re.IGNORECASE)
                      for f in fields):
        return True
    for sentence in re.split(r"[!?\n]|(?<!\d)\.(?!\d)", text):
        for match in _AUTOMATIC_REQUIREMENT.finditer(sentence):
            if not _OPTIONAL.search(sentence[:match.end()]):
                return False
    return True


def schema(fields):
    ids = [f["id"] for f in fields]
    return {"type": "object", "properties": {
        key: {"type": "string", "minLength": 1, "maxLength": 600} for key in ids},
        "required": ids, "additionalProperties": False}


def valid(material, answers):
    fields = material["fields"]
    if not isinstance(answers, dict) or set(answers) != {f["id"] for f in fields}:
        return False
    for field in fields:
        answer = answers[field["id"]]
        if not isinstance(answer, str) or not answer.strip():
            return False
        # A required implementation is allowed only when explicitly part of
        # the approved criterion, never inferred from the example.
        if not compatible_text({"fields": [field]}, answer):
            return False
    return True
