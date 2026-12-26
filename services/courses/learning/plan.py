"""Personal mentor schedule. A reservation has no effect on assessment."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import digest
from . import contracts, progress, work

MINUTE = timedelta(minutes=1)


def _instant(value):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("time zone required")
    return t.astimezone(UTC)


def _slots(prefs, rest, now):
    """Minute-resolution union in UTC. A repeated local hour keeps its offsets."""
    start, end = map(time.fromisoformat, rest)
    try:
        zone = ZoneInfo(prefs["timezone"])
        if prefs["dailyLimit"] > 1440:
            raise ValueError("daily limit")
        modes = defaultdict(set)
        for w in prefs["windows"]:
            t = _instant(w["start"])
            if t.second or t.microsecond or w["minutes"] > 1440:
                raise ValueError("minute precision required")
            for i in range(w["minutes"]):
                instant = t + i * MINUTE
                local = instant.astimezone(zone).time()
                asleep = (
                    (local >= start or local < end)
                    if start > end
                    else start <= local < end
                )
                if instant >= now and not asleep:
                    modes[instant].update(w["modes"])
    except (ValueError, ZoneInfoNotFoundError, OverflowError):
        raise Failure(
            422, "invalid_input", fields=["windows", "timezone", "dailyLimit"]
        ) from None
    return zone, modes


def schedule(prefs, tasks, rest, now):
    """Deadline obligations, indivisible sessions and finally shared reviews."""
    zone, modes = _slots(prefs, rest, now)
    daily = prefs["dailyLimit"]
    dates = {t: t.astimezone(zone).date() for t in modes}
    capacity = sum(min(daily, v) for v in Counter(dates.values()).values())
    used = set()
    totals = Counter()
    conflicts = []
    result = []
    demand = 0

    def priority(item):
        due = _instant(item["due"]) if item["due"] else datetime.max.replace(tzinfo=UTC)
        return (item["state"] == "review", due, -item["minutes"], item["id"])

    starts = sorted(modes)
    for source in sorted(tasks, key=priority):
        item = source.copy()
        item["start"] = None
        result.append(item)
        count = item["minutes"]
        if not count:
            continue
        if item["id"] in prefs["postponed"]:
            item["reason"] = "Отложено по просьбе ученика. Срок не изменён."
            if item.get("deadlineAt") or item["due"] and item["state"] != "review":
                conflicts.append(
                    item["title"]
                    + " — согласуйте новый срок или верните задание в план."
                )
            continue
        demand += count
        needs = set(item["requiredCapabilities"])
        deadline_value = item.get("deadlineAt") or (
            item["due"] if item["state"] != "review" else None
        )
        deadline = _instant(deadline_value) if deadline_value else None
        run = []
        for t in starts:
            day = dates[t]
            if (item["state"] == "review" and item.get("nativeReviewAt")
                and t < _instant(item["nativeReviewAt"])):
                run = []
                continue
            if deadline and t + MINUTE > deadline:
                break
            if t in used or not needs <= modes[t] or totals[day] + count > daily:
                run = []
                continue
            if run and (run[-1] + MINUTE != t or dates[run[-1]] != day):
                run = []
            run.append(t)
            if len(run) == count:
                used.update(run)
                totals[day] += count
                item["start"] = run[0].astimezone(zone).isoformat()
                if (
                    item["state"] == "review"
                    and item["due"]
                    and run[0] > _instant(item["due"])
                ):
                    item["reason"] = (
                        "Повторение перенесено в ближайшее окно. Пропуск не меняет результат."
                    )
                break
        if not item["start"]:
            device = "с экраном" if "screen" in needs else "с голосовой связью"
            message = f"Нужно непрерывное окно {device} на {count} мин"
            if deadline:
                message += " до срока сдачи"
            item["reason"] = message + "."
            conflicts.append(
                item["title"]
                + " — "
                + message
                + ". Добавьте время или пересогласуйте срок."
            )
    return {
        "available": capacity,
        "scheduled": len(used),
        "deficit": max(0, demand - capacity),
        "items": result,
        "conflicts": conflicts,
        "rest": list(rest),
    }


def _item(
    key,
    title,
    records,
    step,
    state,
    minutes,
    mode,
    due,
    source,
    reason,
    *,
    decisions=(),
    submission=None,
    decision_expires_at=None,
    native_review_at=None,
    native_review_ids=(),
    deadline_at=None,
):
    return {
        "id": key,
        "title": title,
        "description": " · ".join(r.manifest["title"] for r in records),
        "minutes": minutes,
        "requiredCapabilities": [mode],
        "due": due,
        "decisionExpiresAt": decision_expires_at,
        "nativeReviewAt": native_review_at,
        "nativeReviewIds": sorted(set(native_review_ids)),
        "deadlineAt": deadline_at,
        "source": source,
        "state": state,
        "enrollmentIds": [r.enrollment["id"] for r in records],
        "step": step,
        "decisions": sorted(set(decisions)),
        "reason": reason,
        "submissionId": submission,
    }


def homework(record, task, attempt):
    m = record.manifest
    step = m["steps"]["homework"]
    eid = record.enrollment["id"]
    state = "assigned"
    minutes = step["minutes"]
    reason = "Для таблицы нужен экран. До сдачи пройдите подготовительные шаги."
    submission = None
    decisions = []
    if attempt:
        revision, submission, operation = attempt
        if submission:
            rows = {
                r["criterion"]: r
                for r in record.rows
                if r["submission"] == submission and r["latest"] == r["revision"]
            }
            decisions = [
                r["observation"] + ":" + str(r["revision"]) for r in rows.values()
            ]
            if (
                operation != "confirmed"
                or set(rows) != set(step["criteria"])
                or any(r["status"] == "disputed" for r in rows.values())
            ):
                state = "waiting"
                minutes = 0
                reason = "Работа сдана. До решения повторять сдачу не нужно."
            else:
                pending = [
                    k
                    for k, r in rows.items()
                    if r["status"] != "current"
                    or r["decision"]["level"] != "complete"
                    or r["decision"]["assistance"]
                ]
                minutes = ceil(minutes * len(pending) / len(rows))
                if pending:
                    state = "correction"
                    reason = "Исправить только эти действия — " + " ".join(
                        m["criteria"][k]["action"] for k in pending
                    )
                else:
                    state = "complete"
                    reason = "Сданная редакция проверена."
        elif revision:
            state = "draft"
            reason = f"Сохранён черновик {revision}. Продолжите с этой редакции."
    return _item(
        "worksheet-" + eid,
        "Таблица требований",
        [record],
        "homework",
        state,
        minutes,
        task["mode"],
        task["external_due"],
        "Внешний срок",
        reason,
        decisions=decisions,
        submission=submission,
        deadline_at=task["external_due"],
    )


def _native_reviews(record, snapshot):
    """Map native review dates to authored goals without inferring criterion evidence."""
    state = (snapshot or {}).get("state") or {}
    schedule = state.get("native_schedule") or {}
    points = {p["id"]: p.get("client_ref") for m in state.get("map", [])
              for p in m.get("knowledge_points", [])}
    goals = record.manifest["goals"]
    dates = {}
    for review in schedule.get("reviews", []):
        goal = points.get(review.get("point_id"))
        if goal not in goals:
            continue
        try:
            date = _instant(review["due_at"]).isoformat()
        except (KeyError, ValueError, TypeError):
            continue
        ident = review.get("id")
        if not isinstance(ident, str) or not ident:
            continue
        if goal not in dates or (_instant(date), ident) < (_instant(dates[goal]["date"]), dates[goal]["id"]):
            dates[goal] = {"date": date, "id": ident}
    return dates


def reviews(records, task, now, native_snapshots=None):
    """Group only reviewed school actions with identical context-independent conditions."""
    groups = defaultdict(list)
    native = {eid: _native_reviews(record, (native_snapshots or {}).get(eid))
              for eid, record in records.items()}
    # A bound path with no schedule receipt has unknown native recommendations.
    # Do not manufacture a review from an expiring decision in that case.
    native_known = set(native_snapshots or {})
    for r in records.values():
        m = r.manifest
        if m["profile"]["id"] not in ("physics-intro", "physics-9"):
            continue
        eid = r.enrollment["id"]
        if eid in native_known and (
            "measure" not in native[eid] or list(m["goals"]["measure"]["criteria"]) != ["distance"]
        ):
            continue
        goal = m["goals"]["measure"]
        criterion = m["criteria"]["distance"]
        key = digest([goal["requirement"], criterion, task["mode"], task["minutes"]])
        goals = progress.score(m, progress._sources(records, r), now)
        skill = next(
            g.criteria[0] for g in goals if g.requirementId == goal["requirement"]["id"]
        )
        bases = [p for p in skill.history if p.accepted]
        effective = bases[-1] if bases else None
        groups[key].append((r, effective))
    consumed = set()

    def deadline(items, goal):
        # External obligations are scoped to a specific course and goal.
        deadlines = task.get("deadlines", {})
        if not deadlines:
            return None
        values = [deadlines.get(r.manifest["course"], {}).get(goal) for r, _ in items]
        return min((v for v in values if v), key=_instant, default=None)

    for key, items in groups.items():
        reasons = [p for _, p in items if p]
        # A due date is tied to the action's validity policy, not to a free slot.
        due = (
            min((p.expires for p in reasons if p.expires), default=None)
            if len(reasons) == len(items)
            else None
        )
        local_dates = []
        cycles = []
        for record, _ in items:
            eid = record.enrollment["id"]
            goal = record.manifest["goals"].get("measure")
            if goal and list(goal["criteria"]) == ["distance"] and "measure" in native[eid]:
                local = native[eid]["measure"]
                local_dates.append(local["date"])
                cycles.append((eid, local["id"], local["date"]))
                consumed.add((eid, "measure"))
        local_due = min(local_dates, key=_instant) if local_dates else None
        cycle_key = digest([key, sorted(cycles)]) if cycles else key
        detail = "Заново проверить полный путь. Чтение графика и направление проверяются отдельно."
        if not due:
            detail = "Нужна самостоятельная проба по определению пути."
        yield _item(
            "review-" + cycle_key,
            "Путь на прямой",
            [r for r, _ in items],
            "measure",
            "review",
            task["minutes"],
            task["mode"],
            local_due or due,
            "Повторение DeepTutor" if local_due else "Срок действия подтверждения" if due else "Диагностика",
            detail,
            decisions=[
                p.observationId + ":" + str(p.decisionRevision) for p in reasons
            ],
            decision_expires_at=due,
            native_review_at=local_due,
            native_review_ids=[local_id for _, local_id, _ in cycles],
            deadline_at=deadline(items, "measure"),
        )
    for eid, dates in native.items():
        record = records[eid]
        for goal, local in dates.items():
            if (eid, goal) in consumed:
                continue
            date = local["date"]
            yield _item(
                "native-review-" + digest([eid, goal, local["id"], date])[:32],
                record.manifest["goals"][goal]["title"],
                [record], goal, "review", task["minutes"], task["mode"], date,
                "Повторение DeepTutor",
                "Повторить тему. Рекомендация сама по себе не подтверждает навык.",
                native_review_at=date,
                native_review_ids=[local["id"]],
                deadline_at=deadline([(record, None)], goal),
            )


def refresh_native(actor):
    """Read native schedules outside the projection transaction, without running a turn."""
    import os
    from pathlib import Path

    import httpx

    from services.knowledge_library.auth import Failure as LibraryFailure

    from ..engine.deeptutor.mastery import MasteryAdapter
    from ..storage import connect
    from . import mastery_guard

    with connect() as db:
        require(authorize(db, *actor.owner, actor.revision), "learn")
        bindings = db.execute("""SELECT b.enrollment,b.id,b.action_version,b.snapshot
            ,b.provider,e.edition_id FROM learning_mastery_bindings b JOIN learning_enrollments e
              ON e.id=b.enrollment AND e.generation=b.generation
            WHERE (e.app_id,e.tenant_id,e.subject_id)=(%s,%s,%s)
              AND e.activated AND NOT e.frozen AND e.executor='deeptutor'
              AND e.stage<>'paused' AND b.status IN ('ready','waiting_input','rejected')
              AND NOT EXISTS (SELECT 1 FROM learning_mastery_commands c
                WHERE c.binding=b.id AND c.status IN ('queued','sent','unknown'))""",
            actor.owner).fetchall()
    result = {}
    for eid, binding, version, snapshot, provider, edition in bindings:
        schedule = None
        try:
            if provider == "portable":
                guard = mastery_guard.read_guard(actor, binding)
                guard.check(binding, "path_read")
                schedule = (((snapshot or {}).get("state") or {}).get("native_schedule"))
            elif os.getenv("COURSES_MASTERY_HOME"):
                guard = mastery_guard.read_guard(actor, binding)
                adapter = MasteryAdapter(Path(os.environ["COURSES_MASTERY_HOME"]), guard=guard)
                schedule = adapter.read_schedule(binding)
        except (Failure, LibraryFailure, RuntimeError, OSError, ValueError, httpx.HTTPError):
            # Unavailable native state cannot establish a current recommendation.
            pass
        state = {**((snapshot or {}).get("state") or {}), "native_schedule": schedule}
        result[eid] = (binding, version, {"state": state})
    return result


def _tasks(db, actor, rules, now, native_snapshots=None):
    records = progress._read(db, actor)
    current = db.execute(
        """SELECT b.enrollment,b.id,b.action_version,b.snapshot FROM learning_mastery_bindings b
        JOIN learning_enrollments e ON e.id=b.enrollment AND e.generation=b.generation
        WHERE b.enrollment=ANY(%s)""", (list(records),)
    ).fetchall()
    snapshots = {eid: snapshot for eid, _bid, _version, snapshot in current}
    if native_snapshots is not None:
        for eid, bid, version, snapshot in current:
            fresh = native_snapshots.get(eid)
            snapshots[eid] = fresh[2] if fresh and fresh[:2] == (bid, version) else {
                "state": {**((snapshot or {}).get("state") or {}), "native_schedule": None}}
    spec = {item["id"]: item for item in rules["items"]}
    for r in records.values():
        m = r.manifest
        e = r.enrollment
        if "homework" in m["steps"]:
            attempt = db.execute(
                """SELECT a.work_revision,s.id,CASE WHEN b.id IS NOT NULL THEN c.status ELSE o.status END
                FROM learning_attempts a LEFT JOIN learning_submissions s ON s.attempt=a.id
                LEFT JOIN outbox_v2 o ON o.operation=s.operation
                LEFT JOIN learning_mastery_commands c ON c.id=s.operation
                  AND c.kind='turn' AND c.payload->>'attemptId'=a.id
                LEFT JOIN learning_mastery_bindings b ON b.id=c.binding AND b.enrollment=a.enrollment
                WHERE a.enrollment=%s AND a.step='homework' ORDER BY a.created DESC LIMIT 1""",
                (e["id"],),
            ).fetchone()
            yield homework(r, spec["worksheet"], attempt)
        elif "distance" not in m["criteria"] and e["stage"] not in (
            "complete",
            "checking",
            "review",
        ):
            step = e["state"]["step"]
            yield _item(
                "lesson-" + e["id"],
                m["title"],
                [r],
                step,
                "lesson",
                m["steps"][step]["minutes"],
                "screen",
                None,
                "Занятие",
                e["state"]["reason"],
            )
    yield from reviews(records, spec["review"], now, snapshots)


def _prefs(db, actor, rules):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    row = db.execute(
        "SELECT version,preferences FROM learning_plans WHERE app_id=%s AND tenant_id=%s AND subject_id=%s",
        actor.owner,
    ).fetchone()
    if row:
        return row
    return 0, {
        "windows": [
            {k: w[k] for k in ("start", "minutes", "modes")} for w in rules["windows"]
        ],
        "timezone": rules["timezone"],
        "dailyLimit": 60,
        "postponed": [],
    }


def report(db, actor, programs, native_snapshots=None):
    rules = programs.seed()["schedule"]
    version, prefs = _prefs(db, actor, rules)
    now = datetime.now(UTC)
    result = schedule(prefs, _tasks(db, actor, rules, now, native_snapshots), rules["rest"], now)
    return contracts.Schedule(version=version, **prefs, **result).model_dump()


def save(db, actor, data, version, programs):
    rules = programs.seed()["schedule"]
    require(authorize(db, *actor.owner, actor.revision), "learn")
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,7))", (digest(actor.owner),)
    )
    actual, _ = _prefs(db, actor, rules)
    work.check(version == actual)
    cleaned = contracts.checked(contracts.PlanChange, data)
    _slots(cleaned, rules["rest"], datetime.now(UTC))
    db.execute(
        """INSERT INTO learning_plans(app_id,tenant_id,subject_id,version,preferences)
            VALUES(%s,%s,%s,%s,%s)
            ON CONFLICT(app_id,tenant_id,subject_id) DO UPDATE SET
            version=excluded.version,preferences=excluded.preferences""",
        (*actor.owner, version + 1, Jsonb(cleaned)),
    )
    return {"version": version + 1, "resourceId": None}
