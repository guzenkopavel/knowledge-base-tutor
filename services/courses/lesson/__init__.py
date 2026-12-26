"""One enrollment is the serialisation boundary. All writes run in the caller's TX."""

from datetime import UTC, datetime

from ..contracts import Failure
from ..rules import after_review, decide_followup, evaluate, next_unfinished
from ..storage import E, J, digest, uid


def _find(manifest, activity_id):
    return next(
        (lesson, task)
        for lesson in manifest["lessons"]
        for task in lesson["activities"]
        if task["id"] == activity_id
    )


def _attempt(e, aid):
    for a in e.get("attempts", []):
        if a["attemptId"] == aid:
            return a
    raise Failure()


def _blocked(e):
    return e.get("pendingOperation") or e.get("transferId") or e.get("blocked")


def _allowed(e):
    if _blocked(e) or e["state"] in ("provisioning", "completed"):
        return []
    if e["paused"]:
        return ["resume"]
    card = e.get("current")
    if card:
        return ["pause", "repeat", "explain", "hint"] + (
            ["answer", "skip"] if card["shown"] else []
        )
    if e.get("nextActivityId"):
        return ["start"] if e["state"] == "ready" else ["next"]
    return []


def _require(e, action):
    if action not in _allowed(e):
        raise Failure(409, "active_attempt")


def view(s, e):
    m = s.edition(e["editionId"])
    l = next((l for l in m["lessons"] if l["id"] == e.get("lessonId")), m["lessons"][0])
    return {
        **{
            k: e.get(k)
            for k in (
                "enrollmentId",
                "editionId",
                "version",
                "state",
                "paused",
                "current",
                "feedback",
                "pendingOperation",
                "next",
            )
        },
        "course": m["course"],
        "edition": m["edition"],
        "lesson": l["id"],
        "scene": l["title"],
        "allowedActions": _allowed(e),
        "requiredCapabilities": m["requiredCapabilities"],
    }


def accepted_answer(s, e):
    """Identify the submitted version of this attempt, including typed answers."""
    if not e.get("attempts") or "learn" not in s.actor.grants:
        return None
    a = e["attempts"][-1]
    if a["state"] not in ("submitted", "confirmed") or not a.get("op"):
        return None
    if a["state"] == "submitted":
        if (
            e.get("pendingOperation") != a["op"]
            or (e.get("current") or {}).get("attemptId") != a["attemptId"]
        ):
            return None
    elif e.get("current") or not e.get("feedback") or e.get("pendingOperation"):
        return None
    row = s.q(
        f"""SELECT v.payload->>'text', COALESCE(t.origin,'typed')
              FROM (SELECT op FROM operations WHERE {E} AND op=%s AND grant_name='learn') o
              JOIN evidence v USING(op) LEFT JOIN input_turns t USING(op)
              WHERE v.expires>now() AND v.payload->>'attemptId'=%s AND v.payload ? 'text'""",
        (*s.u, e["enrollmentId"], a["op"], a["attemptId"]),
    ).fetchone()
    if not row:
        return None
    return {
        "text": row[0],
        "origin": row[1],
        "attemptId": a["attemptId"],
        "operationId": a["op"],
    }


def progress(s, e, *, include_operations=False):
    m = s.edition(e["editionId"])
    states = {g: "pending" for g in m["goals"]}
    answers = (
        dict(
            s.q(
                f"""SELECT op,payload->>'text' FROM evidence JOIN operations USING(op)
            WHERE {E} AND expires>now() AND payload ? 'text' AND grant_name='learn'""",
                (*s.u, e["enrollmentId"]),
            )
        )
        if "learn" in s.actor.grants
        else {}
    )
    operations = {}
    if (
        include_operations
        and "learn" in s.actor.grants
        and s.accessible(e["editionId"])
    ):
        operations = {
            (aid, rev): op
            for aid, rev, op in s.q(
                f"SELECT aid, revision, op FROM verdicts WHERE {E}",
                (*s.u, e["enrollmentId"]),
            )
        }
    attempts = []
    for a in e.get("attempts", []):
        attempts.append(
            {
                k: a.get(k)
                for k in ("attemptId", "activity", "revision", "result", "state")
            }
        )
        if a["state"] in ("confirmed", "skipped") and (
            op := operations.get((a["attemptId"], a["revision"]))
        ):
            attempts[-1]["operationId"] = op
        if a.get("op") in answers and a["state"] in ("confirmed", "invalidated"):
            attempts[-1]["answer"] = answers[a["op"]]
        if a["state"] != "confirmed":
            continue
        for g in a["result"]["criteria"]:
            if g in a["result"]["credit"]:
                states[g] = "met"
            elif states[g] != "met":
                states[g] = "retry"
    goals = [
        {"id": g, "title": title, "state": states[g], "dueAt": e.get("due", {}).get(g)}
        for g, title in m["goals"].items()
    ]
    result = {"goals": goals, "attempts": attempts}
    if include_operations:
        result["version"] = e["version"]
        if s.accessible(e["editionId"]) and (accepted := accepted_answer(s, e)):
            result["accepted"] = accepted
    return result


def persist(s, e, a):
    s.q(
        """INSERT INTO attempts VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
         ON CONFLICT(app_id,tenant_id,subject_id,eid,aid) DO UPDATE
         SET state=excluded.state,details=excluded.details""",
        (*s.u, e["enrollmentId"], a["attemptId"], a["activity"], a["state"], J(a)),
    )


def issue(s, e, kind):
    c = e["current"]
    delivery = uid()
    c.update(deliveryId=delivery, shown=False)
    c["digest"] = digest(
        [e["editionId"], kind, {k: v for k, v in c.items() if k != "digest"}]
    )
    s.q(
        """INSERT INTO deliveries(app_id,tenant_id,subject_id,eid,aid,delivery,kind,digest)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (*s.u, e["enrollmentId"], c["attemptId"], delivery, kind, c["digest"]),
    )
    if kind == "hint":
        e["assistance"].append(
            {
                "attemptId": c["attemptId"],
                "kind": kind,
                "deliveryId": delivery,
                "status": "issued",
            }
        )


def open_card(s, e, activity, aid, previous_id=None):
    m = s.edition(e["editionId"])
    l, task = _find(m, activity if isinstance(activity, str) else activity["id"])
    a = {
        "attemptId": aid,
        "activity": task["id"],
        "state": "awaiting_display",
        "revision": 0,
        "previousId": previous_id,
        "assisted": False,
        "rubric": {g: m["criteria"][g] for g in task["goals"]},
    }
    e["attempts"].append(a)
    persist(s, e, a)
    e.update(
        state="in_lesson",
        lessonId=l["id"],
        feedback=None,
        next=None,
        nextActivityId=task["id"],
        current={
            "activity": task["id"],
            "type": task["type"],
            "goals": task["goals"],
            "prompt": task["prompt"],
            "cue": task["cue"],
            "source": l["source"]["id"],
            "attemptId": aid,
            "assistance": "none",
        },
    )
    issue(s, e, "task")


def _receipt(e, op, state, aid=None, increment=0):
    return {
        "operationId": op,
        "state": state,
        "enrollmentId": e["enrollmentId"],
        "version": e["version"] + increment,
        "attemptId": aid,
    }


def _save(s, e, op, event, aid=None):
    s.save(e, event, op)
    return _receipt(
        e, op, "accepted" if e.get("pendingOperation") else "confirmed", aid
    )


def actions(s, e, op, body):
    action = body["action"]
    _require(e, action)
    c = e.get("current")
    if body.get("attemptId") and (not c or c["attemptId"] != body["attemptId"]):
        raise Failure()
    if body.get("activity") and body["activity"] != e.get("nextActivityId"):
        raise Failure(412, "stale_version")
    aid = c["attemptId"] if c else None
    if action in ("pause", "resume"):
        e["paused"] = action == "pause"
    else:
        _, task = _find(s.edition(e["editionId"]), e["nextActivityId"])
        if action in ("start", "next"):
            aid = uid()
            s.enqueue(op, e, "prepareTask", {"attemptId": aid, "activity": task})
        else:
            a = _attempt(e, aid)
            if action == "hint":
                c.update(assistance="example", hint=task["example"])
                a["assisted"] = True
            elif action == "explain":
                c["explanation"] = task["explanation"]
            a["state"] = "awaiting_display"
            persist(s, e, a)
            issue(s, e, action)
    return _save(s, e, op, action, aid)


def ack(s, e, op, body, delivery_id):
    c = e.get("current")
    if _blocked(e) or e["paused"]:
        raise Failure(409, "active_attempt")
    if not c or (delivery_id, body["attemptId"], body["digest"]) != (
        c["deliveryId"],
        c["attemptId"],
        c["digest"],
    ):
        raise Failure()
    if not s.q(
        f"""UPDATE deliveries SET ack=%s,ack_at=now() WHERE {E}
        AND aid=%s AND delivery=%s AND digest=%s AND ack IS NULL""",
        (
            body["status"],
            *s.u,
            e["enrollmentId"],
            c["attemptId"],
            delivery_id,
            c["digest"],
        ),
    ).rowcount:
        raise Failure(412, "stale_version")
    for entry in e["assistance"]:
        if entry["deliveryId"] == delivery_id:
            entry["status"] = body["status"]
    if body["status"] == "shown":
        from ..interaction.dispatch import teaching_event

        s.assessment_dispatch = teaching_event(s, e)
        c["shown"] = True
        a = _attempt(e, c["attemptId"])
        a["state"] = "open"
        persist(s, e, a)
    else:
        # Retain the requested content through retries, separately from credit.
        kind = s.q(
            f"SELECT kind FROM deliveries WHERE {E} AND aid=%s AND delivery=%s",
            (*s.u, e["enrollmentId"], c["attemptId"], delivery_id),
        ).fetchone()[0]
        issue(s, e, kind)
    return _save(s, e, op, "delivery." + body["status"], c["attemptId"])


def _completed_lessons(manifest, attempts):
    # Snapshot the owner's existing credit while the enrollment is locked.
    # Do not infer success from due dates or pool goals of different answers.
    index = {
        task["id"]: (lesson["id"], set(task["goals"]))
        for lesson in manifest["lessons"]
        for task in lesson["activities"]
    }
    completed = set()
    for attempt in attempts:
        if attempt["state"] == "confirmed" and not attempt["assisted"]:
            lesson_id, goals = index[attempt["activity"]]
            if set(attempt["result"]["credit"]) == goals:
                completed.add(lesson_id)
    return sorted(completed)


def submit(s, e, op, body, aid):
    _require(e, body["action"])
    c = e["current"]
    if c["attemptId"] != aid:
        raise Failure()
    a = _attempt(e, aid)
    if a["state"] != "open" or not c["shown"]:
        raise Failure(409, "active_attempt")
    payload = {"attemptId": aid, "assisted": a["assisted"]}
    if any(prior["state"] == "invalidated" for prior in e["attempts"]):
        payload["completedLessons"] = _completed_lessons(
            s.edition(e["editionId"]), e["attempts"]
        )
    if body["action"] == "answer":
        text = body["text"].strip()
        if not text:
            raise Failure(422, "invalid_input", field="text")
        payload["text"] = text
    a.update(state="submitted", op=op)
    persist(s, e, a)
    s.enqueue(op, e, "evaluate" if body["action"] == "answer" else "skip", payload)
    return _save(s, e, op, "submitted", aid)


def review(s, e, op, body):
    if _blocked(e) or e.get("current"):
        raise Failure(409, "active_attempt")
    a = _attempt(e, body["attemptId"])
    if a["state"] != "confirmed" or body["revision"] != a["revision"]:
        raise Failure(412, "stale_version")
    if not body["reason"].strip():
        raise Failure(422, "invalid_input", field="reason")
    s.enqueue(op, e, "invalidate", body)
    return _save(s, e, op, "review", a["attemptId"])


def _verdict(s, e, a, op, record):
    a["revision"] += 1
    s.q(
        "INSERT INTO verdicts VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (*s.u, e["enrollmentId"], a["attemptId"], a["revision"], op, J(record)),
    )
    persist(s, e, a)


def _invalidate(s, e, op, payload):
    a = _attempt(e, payload["attemptId"])
    a.update(state="invalidated", correction={"op": op, "reason": payload["reason"]})
    _verdict(s, e, a, op, a["correction"])
    due = {}
    for previous in e["attempts"]:
        if previous["state"] in ("confirmed", "skipped"):
            due.update(previous["due"])
    l, _ = _find(s.edition(e["editionId"]), a["activity"])
    excluded = {x["activity"] for x in e["attempts"] if x["assisted"]}
    next_id = after_review(l, excluded)
    e.update(
        due=due,
        state="in_lesson",
        lessonId=l["id"],
        nextActivityId=next_id,
        feedback=None,
        next={
            "action": "next" if next_id else "review",
            "reason": "Результат отменён. Повтори задание.",
        },
    )


def _grade(s, e, lease, result, payload):
    m = s.edition(e["editionId"])
    a = _attempt(e, payload["attemptId"])
    if a["op"] != lease.op or a["state"] != "submitted":
        raise Failure(409, "active_attempt")
    lesson, task = _find(m, a["activity"])
    skip = lease.action == "skip"
    verdict = (
        {"criteria": {}, "credit": [], "reason": "Пропуск без оценки."}
        if skip
        else evaluate(task, payload["text"], a["assisted"], m["criteria"])
    )
    verdict["assistance"] = "example" if a["assisted"] else "none"
    excluded = {x["activity"] for x in e["attempts"] if x["assisted"]}
    completed = payload.get("completedLessons", ())
    if "completedLessons" in payload and completed != _completed_lessons(
        m, e["attempts"]
    ):
        raise Failure(409, "requires_review")
    next_id, _ = decide_followup(
        m, lesson, task, excluded, verdict["credit"], datetime.now(UTC), completed
    )
    if (
        not result.data.get("receipt")
        or result.data.get("activityId", next_id) != next_id
        or result.data.get("native", {}).get("review")
    ):
        raise Failure(409, "requires_review")
    due = result.data["dueAt"]
    if not isinstance(due, dict) or set(due) != set(task["goals"]):
        raise Failure(409, "requires_review")
    a.update(state="skipped" if skip else "confirmed", result=verdict, due=due)
    _verdict(
        s, e, a, lease.op, {"result": verdict, "due": due, "criteria": a["rubric"]}
    )
    e["due"].update(due)
    state = "in_lesson"
    if set(verdict["credit"]) == set(task["goals"]):
        if next_id:
            state = "between_lessons"
        elif next_unfinished(m, lesson, completed) is None:
            state = "completed"
    reason = {
        "completed": "Пройдены занятия этого маршрута.",
        "between_lessons": "Перенеси навык в новую ситуацию.",
    }.get(state, "Попробуй другой вариант." if next_id else "Нужна новая проверка.")
    follow = {
        "action": "next"
        if next_id
        else ("summary" if state == "completed" else "review"),
        "reason": reason,
    }
    e.update(
        state=state, nextActivityId=next_id, current=None, feedback=verdict, next=follow
    )
    return verdict


def apply(s, e, lease, result, payload):
    """TX2 after a matching lease. The worker owns event persistence and commit."""
    aid = payload.get("attemptId")
    receipt = _receipt(e, lease.op, result.state, aid, 1)
    action = lease.action
    if result.state == "rejected":
        if action in ("evaluate", "skip"):
            a = _attempt(e, aid)
            a["state"] = "open"
            persist(s, e, a)
        if action == "bindEnrollment":
            e["state"] = "unavailable"
        receipt["code"] = "unavailable"
        return receipt
    if action == "bindEnrollment":
        first = payload["manifest"]["lessons"][0]
        e.update(
            state="ready",
            lessonId=first["id"],
            nextActivityId=first["activities"][0]["id"],
            current=None,
            attempts=[],
            assistance=[],
            due={},
        )
    elif action == "prepareTask":
        task = payload["activity"]
        card = result.data["card"]
        if task["id"] != e["nextActivityId"] or any(
            card[k] != task[k] for k in ("prompt", "cue")
        ):
            raise Failure(409, "requires_review")
        open_card(s, e, task, aid)
    elif action in ("evaluate", "skip"):
        receipt["result"] = _grade(s, e, lease, result, payload)
        receipt["next"] = e["next"]
    elif action == "invalidate":
        _invalidate(s, e, lease.op, payload)
    else:
        raise Failure(409, "requires_review")
    return receipt
