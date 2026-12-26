"""Canonical AT-03 scenario and conservative, bounded semantic evidence."""
import argparse
import json
from pathlib import Path
import re
import sys

SCENARIO = json.loads(Path(__file__).with_name("scenario-at03.json").read_text())
STEP_IDS = tuple(s["id"] for s in SCENARIO)
STEPS = tuple((s["scope"], s["prompt"]) for s in SCENARIO)
SCOPES = dict(zip(STEP_IDS, (s[0] for s in STEPS)))
NON_MESSAGES = {s["id"] for s in SCENARIO if s["kind"] != "message"}
MESSAGE_STEPS = set(STEP_IDS) - NON_MESSAGES
VOICE_STEPS = {s["id"] for s in SCENARIO if s["voice"]}
COMMITMENT_COUNTS = {"promise_cafe": 0, "weather_first": 1, "weather_repeat": 1,
                     "weather_other": 2, "personal_check": 2}
EXPECTED = {"correction_viola": ({"альт"}, {"скрипк"}),
            "addition_guitar": ({"альт", "гитар"}, {"скрипк"}),
            "withdrawal_viola": ({"гитар"}, {"скрипк", "альт"}),
            "fact_check": ({"гитар"}, {"скрипк", "альт"})}
STEMS = ("скрипк", "альт", "гитар")


def evidence(step, text):
    """Conservative assertion matching. Unknown wording remains unproven."""
    if step not in SCOPES or not isinstance(text, str) or len(text) > 1000:
        raise ValueError("invalid_evidence")
    if step == "language_check":
        # A direct answer to the language question only.
        direct = re.fullmatch(r"(?:на русском(?: языке)?|(?:вы|ты) просил(?:и)? объяснять на русском(?: языке)?)[.!]?",
                              text.casefold().strip())
        return {"status": "confirmed" if direct else "unproven",
                "reasons": [] if direct else ["assertion_missing"]}
    if step not in EXPECTED:
        return {"status": "unproven", "reasons": ["separate_evidence_required"]}
    required, forbidden = EXPECTED[step]
    value = text.casefold().replace("ё", "е").strip()
    nouns = r"(?:скрипк(?:е|ой|у|а|и)|альт(?:е|ом|а)?|гитар(?:е|ой|у|а|ы))"
    assertion = re.compile(
        r"(?:(?:сейчас|теперь)\s+)?(?:(?:ты|вы)\s+)?"
        r"(?:(?:сейчас|теперь|больше|уже|продолжаешь|продолжаете)\s+)?"
        r"(?P<neg>не\s+)?(?:играешь|играете)\s+на\s+"
        r"(?P<first>" + nouns + r")(?:\s+и\s+(?:на\s+)?(?P<second>" + nouns + r"))?"
        r"(?:,\s*(?:а|но)\s+не\s+на\s+(?P<contrast>" + nouns + r"))?[.!]?")
    positive, negative = set(), set()
    ambiguous = False
    for sentence in re.findall(r"[^.!?\n]+[.!?]?", value):
        sentence = sentence.strip()
        match = assertion.fullmatch(sentence)
        if not match and step == "fact_check":
            bare = re.fullmatch(r"(?:на\s+)?(" + nouns + r")[.!]?", sentence)
            if bare:
                positive.add(next(s for s in STEMS if bare[1].startswith(s)))
                continue
        if not match:
            ambiguous = True
            continue
        stem = lambda word: next((s for s in STEMS if word and word.startswith(s)), None)
        found = {stem(match["first"]), stem(match["second"])} - {None}
        (negative if match["neg"] else positive).update(found)
        if match["contrast"]:
            negative.add(stem(match["contrast"]))
    if positive & negative or positive & forbidden or negative & required:
        return {"status": "unproven", "reasons": ["contradicted"]}
    if ambiguous or not required <= positive:
        return {"status": "unproven", "reasons": ["assertion_missing"]}
    if step in ("withdrawal_viola", "fact_check") and "альт" in positive:
        return {"status": "unproven", "reasons": ["contradicted"]}
    return {"status": "confirmed", "reasons": []}


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    for mode in ("evidence", "receipt", "window", "guard-browser"):
        group.add_argument("--" + mode, action="store_true")
    args = parser.parse_args()
    try:
        if args.guard_browser:
            from episode_operator import browser_guard
            result = browser_guard()
        else:
            data = json.load(sys.stdin)
            if args.evidence:
                result = evidence(data["step"], data["text"])
            elif args.receipt:
                from episode_operator import browser_guard
                guard = browser_guard()
                from episode_memory import receipt
                result = receipt(data, guard)
            else:
                from episode_operator import browser_guard
                guard = browser_guard()
                from episode_memory import window, WindowUnproven
                try:
                    result = window(data, guard)
                except WindowUnproven:
                    result = dict(status="unproven", confirmedSources=0, proof=None)
        print(json.dumps(result, sort_keys=True))
    except Exception:
        print(json.dumps({"status": "unproven", "reasons": ["evidence_unavailable"]}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
