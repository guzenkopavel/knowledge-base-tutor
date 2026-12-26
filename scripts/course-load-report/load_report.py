"""Read-only, anonymized AT-06 platform-load evidence report."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from uuid import UUID, uuid5

ROUTES = ("G", "F", "X", "tutor", "grader", "memory")
SPEECH = {"G": 120000, "F": 0, "X": 15360}
PROFILES = [("G",), ("F",), ("X",), ("L",), ("G", "G"), ("G", "F"),
            ("F", "G"), ("F", "F"), ("X", "X"), ("G", "X"), ("X", "G")]
METRICS = {"admitted", "denied", "waiting", "released", "firstMs", "waitMs",
           "audioPackets", "dispatched", "complete", "stopped", "late", "foreign"}


def require(condition):
    if not condition:
        raise ValueError("invalid_evidence")


def private_file(path):
    require(path.resolve(strict=True) == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                and not st.st_mode & 0o077 and st.st_nlink == 1 and st.st_size <= 2_000_000)
        return f.read()


def directory(path):
    st = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISDIR(st.st_mode)
            and st.st_uid == os.getuid() and st.st_mode & 0o777 == 0o700)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(path, canonical=False):
    raw = private_file(path)
    value = json.loads(raw)
    if canonical:
        require(json.dumps(value, sort_keys=True, allow_nan=False).encode() == raw)
    return value, sha(raw)


def schedule(run):
    seed = UUID(run)
    require(str(seed) == run)
    rows = []
    group = dict(G="router", F="router", X="xai", L="local")
    for n, profiles in enumerate(PROFILES):
        for arm in ("AD" if n % 2 == 0 else "DA"):
            index = len(rows)
            pair = len(profiles) == 2
            attempts = list(profiles) + ([profiles[1]] if pair else [])
            rows.append(dict(index=index, arm=arm, profiles=list(profiles), attempts=attempts,
                slots=[str(uuid5(seed, f"slot/{index}/{i}")) for i in range(len(attempts))],
                calls=[str(uuid5(seed, f"call/{index}/{i}")) for i in range(len(profiles))],
                cancel=pair and group[profiles[0]] == group[profiles[1]]))
    return rows


def upper(row):
    counts = Counter(row["attempts"])
    return {r: counts[r] if r in SPEECH else 0 for r in ROUTES}


def number(v):
    return type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 600000


def observation(row, obj):
    require(set(obj) == {"index", "arm", "status", "metrics", "overlap"}
            and (obj["index"], obj["arm"]) == (row["index"], row["arm"])
            and obj["status"] in ("pass", "unproven", "fail")
            and (obj["overlap"] is None or type(obj["overlap"]) is bool))
    ms = obj["metrics"]
    require(isinstance(ms, list) and len(ms) == len(row["slots"]))
    for m in ms:
        require(set(m) == METRICS)
        for k in METRICS - {"firstMs", "waitMs", "complete", "stopped"}:
            require(type(m[k]) is int and 0 <= m[k] <= 100000)
        require(all(m[k] is None or number(m[k]) for k in ("firstMs", "waitMs"))
                and all(type(m[k]) is bool for k in ("complete", "stopped")))
    if obj["status"] == "pass":
        require(all(not m["late"] and not m["foreign"] and m["admitted"] == m["released"] for m in ms))
        require(len(row["profiles"]) == 1 or obj["overlap"] is True)
        for i, (profile, m) in enumerate(zip(row["attempts"], ms)):
            if profile == "L":
                require(not (m["admitted"] or m["denied"] or m["dispatched"]))
            elif not (row["cancel"] and i == 1):
                require(m["admitted"] == m["dispatched"] == 1 and not m["denied"] and m["firstMs"] is not None)
        if row["cancel"]:
            a, b, c = ms
            require(a["stopped"] and a["audioPackets"] and not a["complete"]
                    and b["stopped"] and b["waiting"] and b["denied"] and not b["complete"]
                    and not b["audioPackets"] and not b["dispatched"] and c["complete"] and c["audioPackets"])
        else:
            require(all(m["complete"] and m["audioPackets"] for m in ms))
    return obj


def snapshot_window(db, s):
    require(set(s) == {"counts", "last", "spent", "through"} and set(s["counts"]) == set(ROUTES))
    require(all(type(v) is int and v >= 0 for v in
                [s["last"], s["spent"], s["through"], *s["counts"].values()]))
    require(s["through"] <= s["last"] and
            (s["last"] == 0 or db.execute("SELECT 1 FROM dispatch WHERE rowid=?", (s["last"],)).fetchone()))
    counts = dict(db.execute("SELECT route,count(*) FROM dispatch WHERE state!='unsent' AND rowid<=? GROUP BY route",
                             (s["last"],)))
    require(all(counts.get(r, 0) == s["counts"][r] for r in ROUTES) and not set(counts) - set(ROUTES))
    tail = db.execute("""SELECT coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0)
      FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal)
      WHERE d.rowid>? AND d.rowid<=? AND d.state!='unsent'""", (s["through"], s["last"])).fetchone()[0]
    matches = [(seq, r, x) for seq, r, x in db.execute(
        "SELECT seq,router_micro,xai_bound FROM billing_window WHERE through_id=?", (s["through"],))
        if r + x + tail == s["spent"]]
    require(matches and len({(r, x) for _, r, x in matches}) == 1)
    return max(matches)


def dispatch_evidence(db, row, manifest, cfg, end):
    expected = dict(zip(row["slots"], row["attempts"]))
    required = {s for s, p in expected.items() if p != "L"}
    if row["cancel"]:
        required.discard(row["slots"][1])
    counts, states, anomalies = Counter(), Counter(), Counter()
    seen, observed, reserve, actual, known = set(), [], 0, 0, 0
    sql = """SELECT run,slot,ordinal,route,state,status,tariff,reserve,actual,bytes
             FROM dispatch WHERE rowid>? AND rowid<=? ORDER BY rowid"""
    for run, slot, ordinal, route, state, status, tariff, held, charged, size in db.execute(
            sql, (manifest["before"]["last"], end)):
        if run != cfg["run"] or slot not in expected:
            anomalies["foreign"] += 1
            continue
        if slot in seen or ordinal != 0 or route != expected[slot] or route not in SPEECH:
            anomalies["duplicateOrWrongBinding"] += 1
            continue
        seen.add(slot)
        policy = cfg["profiles"].get(route, {})
        if (tariff != policy.get("tariff") or held != policy.get("perRequest")
                or type(size) is not int or not 0 < size <= policy.get("maxBytes", 0)):
            anomalies["tariffOrSize"] += 1
        if state == "unsent" and charged == 0 and slot not in required:
            states["unsent"] += 1
            continue
        if slot not in required:
            anomalies["unexpected"] += 1
        else:
            counts[route] += 1
        states[state if state in ("unknown", "reserved", "dispatched", "failed", "unsent") else "other"] += 1
        reserve += held if type(held) is int and held >= 0 else 0
        if type(charged) is int and charged >= 0:
            actual += charged
            known += 1
        observed.append(dict(attempt=row["slots"].index(slot) + 1, ordinal=ordinal,
            route=route, state=state if state in ("unknown", "reserved", "dispatched", "failed", "unsent") else "other",
            status=status if type(status) is int and 0 <= status <= 599 else None,
            reservedMicroUsd=held if type(held) is int and held >= 0 else None,
            recordedActualMicroUsd=charged if type(charged) is int and charged >= 0 else None,
            bytes=size if type(size) is int and 0 <= size <= 10000000 else None))
        if state != "unknown" or status != 200 or charged is not None:
            anomalies["unprovenDispatch"] += 1
    missing = len(required - {s for s in seen if s in required})
    return dict(sentByRoute=dict(counts), states=dict(states), anomalies=dict(anomalies),
                missing=missing, reservedMicroUsd=reserve, recordedActualMicroUsd=actual if known else None,
                actualKnownCount=known, dispatches=observed)


def sample(path):
    if not path.exists():
        return None
    obj, _ = load(path)
    require(set(obj) == {"load", "cpuCount"} and isinstance(obj["load"], list)
            and len(obj["load"]) == 3 and all(number(x) for x in obj["load"])
            and type(obj["cpuCount"]) is int and 0 < obj["cpuCount"] <= 65536)
    return obj


def policy(db, row, before, cfg, bound):
    require(set(cfg) == {"fishVoice", "googleRoute", "grader", "memory", "profiles", "requests", "run", "total", "tutor"})
    UUID(cfg["run"])
    limits = upper(row)
    require(cfg["total"] == 10_000_000 and set(cfg["profiles"]) == {r for r in SPEECH if limits[r]})
    require(cfg["requests"] == sum(before["counts"].values()) + sum(limits.values()))
    amounts = dict(db.execute("""SELECT route,sum(coalesce(actual,reserve)) FROM dispatch
        WHERE state!='unsent' AND rowid<=? GROUP BY route""", (before["last"],)))
    prices = {}
    for route in ROUTES:
        if route in SPEECH and not limits[route]:
            continue
        p = cfg["profiles"][route] if route in SPEECH else cfg[route]
        price = p["perRequest"]
        require(type(price) is int and price >= 0 and
                (price == SPEECH[route] if route in SPEECH else price == 22000))
        require(p["requests"] == before["counts"][route] + limits[route]
                and p["microUsd"] == amounts.get(route, 0) + limits[route] * price)
        if route == "X":
            require(p["tariff"] == "dec24-xai-15" and 15 * p["maxBytes"] <= price)
        prices[route] = price
    require(bound == sum(limits[r] * prices[r] for r in limits if limits[r])
            and before["spent"] + bound <= cfg["total"])


FILES = ("manifest.json", "pilot.json", "started", "child.claim", "observation.json", "done.json",
         "failure.json", "load-before.json", "load-after.json")


def stamps(folder):
    result = {}
    for name in FILES:
        p = folder / name
        try:
            st = p.lstat()
            result[name] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            result[name] = None
    return result


def report(base, ledger, plan_sha, opening, anchors=None, anchors_sha=None):
    directory(base)
    require(re.fullmatch("[0-9a-f]{64}", plan_sha) is not None)
    plan, actual_sha = load(base / "plan.json", canonical=True)
    require(actual_sha == plan_sha and set(plan) == {"baseline", "openingSha", "rows", "run", "sources"})
    require(plan["rows"] == schedule(plan["run"]) and sha(private_file(opening)) == plan["openingSha"])
    require(set(plan["sources"]) == {"baseline", "baselineDependency", "candidate", "dependencies", "operator", "platform"})
    require(all(isinstance(plan["sources"][k], str) and re.fullmatch("[0-9a-f]{64}", plan["sources"][k])
                for k in ("baseline", "baselineDependency", "candidate", "dependencies", "operator"))
            and isinstance(plan["sources"]["platform"], str))
    require((anchors is None) == (anchors_sha is None))
    pins = {}
    if anchors is not None:
        anchored, digest = load(anchors)
        require(digest == anchors_sha and set(anchored) == {"planSha", "groups"}
                and anchored["planSha"] == plan_sha and isinstance(anchored["groups"], dict))
        pins = anchored["groups"]
        for index, values in pins.items():
            require(index in {str(i) for i in range(len(plan["rows"]))} and isinstance(values, dict)
                    and values and set(values) <= {"manifestSha", "observationSha", "doneSha"}
                    and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in values.values()))
    require((base / "group-0/cost.sqlite").resolve(strict=True) == ledger)
    require(ledger.resolve(strict=True) == ledger)
    st = ledger.stat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    groups, previous, blocked = [], plan["baseline"], False
    observed_stamps, bounds, billing_run = {}, {}, None
    quarantine = (base / "quarantine").exists()
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        snapshot_window(db, previous)
        current_last = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch").fetchone()[0]
        for row in plan["rows"]:
            index = row["index"]
            folder = base / ("group-" + str(index))
            summary = dict(index=index, arm=row["arm"], profiles=row["profiles"],
                           kind="pair" if len(row["profiles"]) == 2 else "single",
                           state="not_prepared", outcome=None, overlap=None)
            groups.append(summary)
            if not folder.exists():
                blocked = True
                continue
            directory(folder)
            require(not blocked)
            stamp = stamps(folder)
            observed_stamps[folder] = stamp
            m, msha = load(folder / "manifest.json", canonical=True)
            cfg, csha = load(folder / "pilot.json", canonical=True)
            require(set(m) == {"row", "before", "bound", "routerSha", "planSha", "configSha"}
                    and m["row"] == row and m["planSha"] == plan_sha and m["configSha"] == csha
                    and m["before"] == previous and re.fullmatch("[0-9a-f]{64}", m["routerSha"]))
            require((folder / "cost.sqlite").resolve(strict=True) == ledger)
            policy(db, row, previous, cfg, m["bound"])
            require(billing_run is None or billing_run == cfg["run"])
            billing_run = cfg["run"]
            summary.update(state="prepared", boundMicroUsd=m["bound"], manifestSha=msha,
                           plannedCancellation=row["cancel"],
                           loadBefore=sample(folder / "load-before.json"),
                           loadAfter=sample(folder / "load-after.json"))
            started = (folder / "started").exists()
            claimed = (folder / "child.claim").exists()
            if not started:
                require(not any((folder / f).exists() for f in ("child.claim", "observation.json", "done.json", "failure.json")))
                blocked = True
                continue
            bounds[index] = (previous["last"], None)
            claim, _ = load(folder / "started")
            require(set(claim) == {"approval", "parent"} and claim["approval"] == msha
                    and type(claim["parent"]) is int and claim["parent"] > 0)
            if claimed:
                require(private_file(folder / "child.claim") == msha.encode())
            summary["state"] = "started" if claimed else "starting"
            obs = None
            if (folder / "observation.json").exists():
                require(claimed)
                obs, osha = load(folder / "observation.json", canonical=True)
                observation(row, obs)
                summary.update(observationOutcome=obs["status"], overlap=obs["overlap"], observationSha=osha,
                    metrics=obs["metrics"], attemptProfiles=row["attempts"],
                    playbackEvidence="simulated_player_not_C4")
            done = None
            if (folder / "done.json").exists():
                done, dsha = load(folder / "done.json", canonical=True)
                require(set(done) == {"status", "reconciled", "snapshot", "manifestSha", "observationSha"}
                        and done["status"] in ("pass", "unproven") and type(done["reconciled"]) is bool
                        and done["manifestSha"] == msha
                        and done["observationSha"] == (osha if obs is not None else None))
                require(done["status"] != "pass" or
                        done["reconciled"] and obs is not None and obs["status"] == "pass")
                require(done["snapshot"]["last"] >= previous["last"])
                end = done["snapshot"]["last"]
                summary.update(state="closed" if done["reconciled"] else "unreconciled",
                               doneSha=dsha, reconciled=done["reconciled"], outcome=done["status"])
            else:
                end = current_last
                summary["reconciled"] = False
            require(end >= previous["last"])
            bounds[index] = (previous["last"], end if done and done["reconciled"] else None)
            evidence = dispatch_evidence(db, row, m, cfg, end)
            summary["dispatch"] = evidence
            if done and done["reconciled"]:
                before_w = snapshot_window(db, previous)
                after_w = snapshot_window(db, done["snapshot"])
                require(after_w[0] >= before_w[0] and after_w[1] >= before_w[1] and after_w[2] >= before_w[2])
                summary["billing"] = dict(fromWindow=before_w[0], toWindow=after_w[0],
                    routerAccountDeltaMicroUsd=after_w[1] - before_w[1],
                    xaiBoundDeltaMicroUsd=after_w[2] - before_w[2],
                    sharedSpentDeltaMicroUsd=done["snapshot"]["spent"] - previous["spent"])
                require(summary["billing"]["sharedSpentDeltaMicroUsd"] <= m["bound"])
                require(summary["billing"]["sharedSpentDeltaMicroUsd"] >= 0)
                if done["status"] == "pass":
                    expected = Counter(row["attempts"])
                    expected.pop("L", None)
                    if row["cancel"]:
                        expected[row["attempts"][1]] -= 1
                    require(not evidence["missing"] and not evidence["anomalies"]
                            and Counter(evidence["sentByRoute"]) == +expected)
                    next_counts = {r: previous["counts"][r] + evidence["sentByRoute"].get(r, 0) for r in ROUTES}
                    require(done["snapshot"]["counts"] == next_counts)
                    previous = done["snapshot"]
                else:
                    blocked = True
            else:
                blocked = True
            if (folder / "failure.json").exists():
                failure, _ = load(folder / "failure.json", canonical=True)
                require(set(failure) == {"status", "phase"} and failure["status"] == "unproven"
                        and failure["phase"] in ("child", "observation", "ledger"))
                summary["failurePhase"] = failure["phase"]
                blocked = True
            summary["integrity"] = "verified" if done and done["status"] == "pass" and not evidence["anomalies"] else "incomplete"
        # A late dispatch for this campaign must never become another group's charge.
        slot_groups = {slot: r["index"] for r in plan["rows"] for slot in r["slots"]}
        late, foreign_shared = 0, 0
        for run, slot, rowid in db.execute("SELECT run,slot,rowid FROM dispatch WHERE rowid>? ORDER BY rowid",
                                            (plan["baseline"]["last"],)):
            index = slot_groups.get(slot)
            if index is None or run != billing_run:
                foreign_shared += 1
                continue
            lo, hi = bounds.get(index, (None, None))
            if lo is None or rowid <= lo or hi is not None and rowid > hi:
                late += 1
        db.rollback()
    for index, values in pins.items():
        group = groups[int(index)]
        require(all(group.get(key) == value for key, value in values.items()))
    require(all(stamps(p) == s for p, s in observed_stamps.items())
            and {base / ("group-" + str(i)) for i in range(len(plan["rows"]))
                 if (base / ("group-" + str(i))).exists()} == set(observed_stamps)
            and quarantine == (base / "quarantine").exists())
    counts = Counter(g["state"] for g in groups)
    outcomes = Counter(g["outcome"] if g["state"] == "closed" else "unknown" for g in groups)
    return dict(schema=1, campaign="load1", planSha=plan_sha, planned=len(groups),
        plannedAttempts=sum(len(r["slots"]) for r in plan["rows"]),
        skipped=0, externallyPinnedArtifacts=sum(len(v) for v in pins.values()),
        nextCommand='python -B scripts/course-load-report/load_report.py --campaign "$CAMPAIGN" '
                    '--ledger "$LEDGER" --opening "$OPENING" --plan-sha "$PLAN_SHA" --format markdown',
        states=dict(counts), outcomes=dict(outcomes), quarantined=quarantine, groups=groups,
        lateDispatches=late, otherSharedRows=foreign_shared,
        nextAction=("independent_review_no_replay" if quarantine or late or foreign_shared or any(
                    g.get("failurePhase") or g["state"] in ("unreconciled", "closed") and g["outcome"] != "pass"
                    for g in groups)
                    else "wait_for_active_group" if any(g["state"] in ("started", "starting") for g in groups)
                    else "review_prepared_group" if any(g["state"] == "prepared" for g in groups)
                    else "review_next_group" if counts["not_prepared"] else "review_complete"),
        limitations=["Simulated PCM playback does not establish C4 or audible quality.",
                     "Shared router account deltas and xAI bounds are not per-request invoices.",
                     "Load samples are descriptive host observations and are not latency corrections.",
                     "Runtime source fingerprints are recorded in the plan, not recomputed by this report.",
                     "Open groups and missing measurements remain unproven."])


def markdown(result):
    lines = ["# AT-06 load1", "", f"План {result['planned']}, состояния {result['states']}.",
             f"Исходы {result['outcomes']}. Карантин {result['quarantined']}.",
             f"Поздние отправки {result['lateDispatches']}, другие общие строки {result['otherSharedRows']}.",
             f"Следующее действие {result['nextAction']}.", "",
             f"Повторная проверка только для чтения: `{result['nextCommand']}`.", "",
             "| Группа | Версия | Голоса | Состояние | Исход | Перекрытие | Резерв, мкUSD |",
             "|---|---|---|---|---|---|---|"]
    for g in result["groups"]:
        lines.append("| " + " | ".join(map(str, (g["index"], g["arm"], "/".join(g["profiles"]),
            g["state"], g["outcome"] or "unknown", g["overlap"], g.get("boundMicroUsd", "—")))) + " |")
    lines += ["", "## Сверка групп", ""]
    for g in result["groups"]:
        if "dispatch" not in g:
            continue
        d = g["dispatch"]
        lines.append(f"- {g['index']} · отправки {d['sentByRoute']}, состояния {d['states']}, "
                     f"пропуски {d['missing']}, отклонения {d['anomalies']}, резерв {d['reservedMicroUsd']} мкUSD.")
        if "billing" in g:
            b = g["billing"]
            lines.append(f"  Окна {b['fromWindow']}→{b['toWindow']}, маршрутизатор "
                         f"{b['routerAccountDeltaMicroUsd']}, xAI верх {b['xaiBoundDeltaMicroUsd']} мкUSD.")
        for k in ("loadBefore", "loadAfter"):
            if g.get(k):
                lines.append(f"  {k} · {g[k]['load']}, CPU {g[k]['cpuCount']}.")
    lines += ["", "## Попытки и очередь", "",
              "| Группа/попытка | Голос | Допуск | Отказ | Ожидание | Освобождение | Отправка | Завершено | Стоп | Поздние | Чужие | Первый PCM, мс | Ожидание, мс |",
              "|---|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|"]
    for g in result["groups"]:
        for i, m in enumerate(g.get("metrics", [])):
            values = (f"{g['index']}/{i+1}", g["attemptProfiles"][i], m["admitted"], m["denied"],
                      m["waiting"], m["released"], m["dispatched"], m["complete"], m["stopped"],
                      m["late"], m["foreign"], m["firstMs"], m["waitMs"])
            lines.append("| " + " | ".join(map(str, values)) + " |")
    lines += ["", "## Отправки по порядку", "",
              "| Группа/попытка | Номер | Маршрут | Состояние | HTTP | Резерв, мкUSD | Факт записи, мкUSD |",
              "|---|---:|---|---|---:|---:|---:|"]
    for g in result["groups"]:
        for d in g.get("dispatch", {}).get("dispatches", []):
            values = (f"{g['index']}/{d['attempt']}", d["ordinal"], d["route"], d["state"],
                      d["status"], d["reservedMicroUsd"], d["recordedActualMicroUsd"])
            lines.append("| " + " | ".join(map(str, values)) + " |")
    lines += ["", "## Ограничения", "", *("- " + s for s in result["limitations"]), ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--opening", type=Path, required=True)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--anchors", type=Path)
    parser.add_argument("--anchors-sha")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args()
    try:
        result = report(args.campaign, args.ledger, args.plan_sha, args.opening, args.anchors, args.anchors_sha)
        print(markdown(result) if args.format == "markdown" else json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RuntimeError, sqlite3.Error):
        print("Invalid or changing evidence; no report produced", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
