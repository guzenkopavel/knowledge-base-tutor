"""Check explicit claims of displaying a lesson view against actual receipts."""

import re

_CLAIM = re.compile(
    r"(?:\bя\s+(?:уже\s+)?(?:открыл[аи]?|показал[аи]?|вывел[аи]?)\b|"
    r"\b(?:i(?:'ve| have)?|we(?:'ve| have)?)\s+(?:already\s+)?(?:opened|shown|displayed)\b)"
    r"[^.!?\n]{0,160}?\b(?:визуализац\w*|график\w*|линейк\w*|представлени\w*|"
    r"диаграмм\w*|visuali[sz]ation|graphs?|ruler|view|plot|chart)\b[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)
_GOAL = re.compile(r"\bF\d+\b", re.IGNORECASE)


def _supports(claim, refs):
    goals = {g.lower() for g in _GOAL.findall(claim)}
    for ref in refs:
        if ref.get("type") != "object" or not ref.get("active") or ref.get("status") != "shown":
            continue
        identifiers = {str(ref.get(k, "")).lower() for k in ("goal", "goalLabel")}
        if goals and not goals <= identifiers:
            continue
        parts = set(ref.get("shownParts", []))
        if not parts:
            continue
        if (re.search(r"график|graph|plot|chart", claim, re.IGNORECASE)
            and not parts.intersection({"position", "distance"})):
            continue
        if re.search(r"линейк|ruler", claim, re.IGNORECASE) and "ruler" not in parts:
            continue
        return True
    return False


def display_claim_projection(text, refs, language):
    """Keep original in the private journal and project unverified claims as status."""
    warning = ("[Показ материала не подтверждён.]" if language == "ru"
               else "[The display of this material has not been confirmed.]")

    def replace(match):
        claim = match.group()
        if claim.endswith("?") or _supports(claim, refs):
            return claim
        return warning

    return _CLAIM.sub(replace, text)
