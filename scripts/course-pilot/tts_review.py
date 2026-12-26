"""Private local adjudication sheet. No decoding until both listeners finish."""

import json
import os
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from tts_blind import DIMS, validate_check
from tts_series import corpus


def review(folder):
    items = [
        json.loads(line) for line in (folder / "index.jsonl").read_text().splitlines()
    ]
    samples = {i["slot"]: i for i in items if i["status"] == "ok"}
    db = sqlite3.connect((folder / "blind.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT listener,position,slot,first,code,score FROM trial ORDER BY listener,position"
        ).fetchall()
        groups = db.execute(
            "SELECT listener,row_num,take,choices,rating FROM comparison ORDER BY rowid"
        ).fetchall()
    finally:
        db.close()
    complete = Counter(person for person, _, _, _, _, score in rows if score)
    summary = {"available": len(samples), "completed": [complete[x] for x in (1, 2)]}
    if not samples or any(
        {r[2] for r in rows if r[0] == p and r[5]} != set(samples) for p in (1, 2)
    ):
        return summary
    # A missing comparison must never unlock the identities, even if all
    # remaining rows happen to have a rating.
    keys = {(i["row"], i["pass"], i["code"]) for i in samples.values()}
    batches = {(row, take) for row, take, _ in keys}
    initial = {(f"{i:02}", 1) for i in range(1, 7)}
    full = {(f"{i:02}", t) for i in range(1, 13) for t in (1, 2)}
    expected = {(p, row, take) for p in (1, 2) for row, take in batches}
    actual = {(p, row, take) for p, row, take, _, _ in groups}
    if (
        batches not in (initial, full)
        or len(keys) != len(samples)
        or len(items) != len(samples)
        or keys != {(r, t, c) for r, t in batches for c in "LGXF"}
        or expected != actual
    ):
        return {**summary, "incomplete": True}
    codes_by_batch = defaultdict(set)
    for person, _, slot, _, alias, _ in rows:
        record = samples[slot]
        codes_by_batch[person, record["row"], record["pass"]].add(alias)
    for person, number, take, raw, rating in groups:
        codes = json.loads(raw)
        if len(codes) != 4 or set(codes) != codes_by_batch[person, number, take]:
            return {**summary, "incomplete": True}
        if rating:
            validate_check(json.loads(rating), codes, number)
    if any(not g[4] for g in groups):
        summary["comparisons"] = [
            sum(1 for g in groups if g[0] == p and g[4]) for p in (1, 2)
        ]
        summary["required"] = [sum(1 for g in groups if g[0] == p) for p in (1, 2)]
        return summary
    texts = corpus()
    pairs = defaultdict(list)
    ratings = defaultdict(list)
    first_ratings = defaultdict(list)
    repeat_ratings = defaultdict(list)
    for person, position, slot, first, code, score in rows:
        item = samples[slot]
        row = item["row"]
        language = (
            "RU"
            if row in {"02", "04", "09"}
            else "mixed"
            if row in {"05", "11"}
            else "EN"
        )
        value = json.loads(score)
        key = item["code"] + "/" + language
        ratings[key].append(value)
        (first_ratings if first else repeat_ratings)[key].append(value)
        pairs[slot].append(
            dict(
                listener=person,
                order=position + 1,
                first=bool(first),
                code=code,
                **value,
            )
        )
    aliases = {code: slot for _, _, slot, _, code, _ in rows}
    votes = Counter()
    scores = defaultdict(lambda: defaultdict(list))
    preferences = defaultdict(list)
    for person, number, take, order, raw in groups:
        rating = json.loads(raw)
        vote = rating["preferred"]
        chosen = "tie" if vote == "tie" else samples[aliases[vote]]["code"]
        votes[chosen] += 1
        preferences[number + "/" + str(take)].append(
            {"listener": person, "chosen": chosen}
        )
        for position, code in enumerate(json.loads(order)):
            slot = aliases[code]
            sample = samples[slot]
            detail = rating["versions"][code]
            entry = next(v for v in pairs[slot] if v["listener"] == person)
            entry["comparison"] = dict(order=position + 1, **detail)
            for name, value in detail.items():
                if name != "defects":
                    scores[sample["code"]][name].append(value)
    summary["votes"] = dict(votes)
    summary["preferences"] = dict(preferences)
    summary["comparisonRatings"] = {
        profile: {metric: dict(Counter(values)) for metric, values in dims.items()}
        for profile, dims in scores.items()
    }
    for field, values in (
        ("ratings", ratings),
        ("firstRatings", first_ratings),
        ("repeatRatings", repeat_ratings),
    ):
        summary[field] = {
            key: {
                d: {
                    "median": median(v[d] for v in group),
                    "distribution": dict(Counter(v[d] for v in group)),
                }
                for d in DIMS
            }
            for key, group in values.items()
        }
    summary["check"] = []
    for slot, (a, b) in pairs.items():
        item = samples[slot]
        mismatch = [d for d in DIMS + ["language", "heard"] if a[d] != b[d]]
        if set(a["defects"]) != set(b["defects"]):
            mismatch.append("defects")
        for metric in a.get("comparison", {}):
            if metric == "order":
                continue
            left = a["comparison"][metric]
            right = b["comparison"][metric]
            if set(left) != set(right) if metric == "defects" else left != right:
                mismatch.append("comparison." + metric)
        summary["check"].append(
            {
                "row": item["row"],
                "reference": texts[item["row"]],
                "profile": item["code"],
                "take": item["pass"],
                "disagreement": mismatch,
                "listeners": [a, b],
            }
        )
    return summary


if __name__ == "__main__":
    print(
        json.dumps(
            review(Path(os.environ["COURSES_TTS_DIRECTORY"]) / "corpus"),
            ensure_ascii=False,
            indent=2,
        )
    )
