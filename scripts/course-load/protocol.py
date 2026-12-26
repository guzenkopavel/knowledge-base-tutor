"""AT-06 registration and bounded group policy. Import has no side effects."""
from collections import Counter
import hashlib
import json
from uuid import UUID, uuid5

SINGLES = ("G", "F", "X", "L")
PAIRS = (("G", "G"), ("G", "F"), ("F", "G"), ("F", "F"),
         ("X", "X"), ("G", "X"), ("X", "G"))
GROUP = {"G": "router", "F": "router", "X": "xai", "L": "local"}
ROUTES = ("G", "F", "X", "tutor", "grader", "memory")
TEXT = ("Tea, please.", "A room, please.", "Thank you.")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def schedule(run):
    seed = UUID(run)
    rows = []
    for n, profiles in enumerate([(p,) for p in SINGLES] + list(PAIRS)):
        for arm in (("A", "D") if n % 2 == 0 else ("D", "A")):
            index = len(rows)
            pair = len(profiles) == 2
            attempts = list(profiles) + ([profiles[1]] if pair else [])
            slots = [str(uuid5(seed, f"slot/{index}/{i}")) for i in range(len(attempts))]
            calls = [str(uuid5(seed, f"call/{index}/{i}")) for i in range(len(profiles))]
            rows.append(dict(index=index, arm=arm, profiles=list(profiles), slots=slots,
                             calls=calls, attempts=attempts,
                             cancel=pair and GROUP[profiles[0]] == GROUP[profiles[1]]))
    return rows


def upper(row):
    counts = Counter(row["attempts"])
    return {r: counts[r] if r in ("G", "F", "X") else 0 for r in ROUTES}


def validate(run, rows):
    if rows != schedule(run):
        raise ValueError("Changed registration")
    slots = [s for row in rows for s in row["slots"]]
    calls = [s for row in rows for s in row["calls"]]
    if len(rows) != 22 or len(slots) != 50 or len(set(slots + calls)) != len(slots + calls):
        raise ValueError("Invalid registration")
    return rows


def group_bound(row, tariffs):
    if set(tariffs) != set(ROUTES) or any(type(x) is not int or x < 0 for x in tariffs.values()):
        raise ValueError("Invalid tariff")
    if (tariffs["G"], tariffs["F"], tariffs["X"]) != (120000, 0, 15360):
        raise ValueError("Unverified speech tariff")
    return sum(n * tariffs[r] for r, n in upper(row).items())


def validate_result(row, result):
    # Unknown or incomplete observations never become a successful overlap.
    if not isinstance(result, dict) or set(result) != {"index", "arm", "status", "metrics", "overlap"}:
        raise ValueError("Invalid result")
    if (result["index"], result["arm"]) != (row["index"], row["arm"]):
        raise ValueError("Wrong result binding")
    if result["status"] not in ("pass", "unproven", "fail"):
        raise ValueError("Invalid result status")
    if result["overlap"] is not None and type(result["overlap"]) is not bool:
        raise ValueError("Invalid overlap")
    metrics = result["metrics"]
    if not isinstance(metrics, list) or len(metrics) != len(row["slots"]):
        raise ValueError("Incomplete attempt metrics")
    fields = {"admitted", "denied", "waiting", "released", "firstMs", "waitMs",
              "audioPackets", "dispatched", "complete", "stopped", "late", "foreign"}
    import math
    for m in metrics:
        if not isinstance(m, dict) or set(m) != fields:
            raise ValueError("Invalid metric fields")
        for key in ("admitted", "denied", "waiting", "released", "audioPackets", "dispatched", "late", "foreign"):
            if type(m[key]) is not int or not 0 <= m[key] <= 100000:
                raise ValueError("Invalid counter")
        for key in ("firstMs", "waitMs"):
            if m[key] is not None and (type(m[key]) not in (int, float) or not math.isfinite(m[key])
                                       or not 0 <= m[key] <= 600000):
                raise ValueError("Invalid timing")
        if type(m["complete"]) is not bool or type(m["stopped"]) is not bool:
            raise ValueError("Invalid terminal state")
    if result["status"] == "pass":
        if any(m["late"] or m["foreign"] or m["admitted"] != m["released"] for m in metrics):
            raise ValueError("Unsafe successful result")
        if len(row["profiles"]) == 2 and result["overlap"] is not True:
            raise ValueError("Missing simultaneous admission evidence")
        for profile, m in zip(row["attempts"], metrics):
            if profile != "L" and not (row["cancel"] and m is metrics[1]):
                if m["admitted"] != 1 or m["dispatched"] != 1 or m["denied"] or m["firstMs"] is None:
                    raise ValueError("Missing cloud admission proof")
            if profile == "L" and (m["admitted"] or m["denied"] or m["dispatched"]):
                raise ValueError("Unexpected local cloud admission")
        if row["cancel"]:
            a, b, c = metrics
            if not (a["stopped"] and a["audioPackets"] and not a["complete"]
                    and b["stopped"] and b["waiting"] and b["denied"] and not b["complete"]
                    and b["audioPackets"] == 0 and b["dispatched"] == 0 and c["complete"] and c["audioPackets"]):
                raise ValueError("Missing cancellation proof")
        elif not all(m["complete"] and m["audioPackets"] for m in metrics):
            raise ValueError("Missing playback proof")
    return result
