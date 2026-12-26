"""Learner views, built from current rights, never from a client-supplied identity."""

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..storage import connect, uid
from . import mastery, profiles, session, subscription, work
from .executor import gateway
from .methods import _graph


def choice(key, manifest, detail):
    return {
        "id": key,
        "title": manifest["title"],
        "description": detail,
        "minutes": sum(s["minutes"] for s in manifest["steps"].values()),
        "requiredCapabilities": manifest["requiredCapabilities"],
    }


def catalog(db, actor, teacher_names, templates=None):
    from . import pilot_access

    courses = [
        {**choice(eid, m, m["course"]), "canPrepare": templates is None or m["course"] in templates, "requiredCapabilities":
            list(dict.fromkeys([*m["requiredCapabilities"], *(["mastery.v1"] if mastery.selected(eid, db, actor) else [])]))}
        for eid, m in db.execute(
            """SELECT d.id,d.manifest FROM learning_courses c
        JOIN learning_editions d ON d.app_id=c.app_id AND d.tenant_id=c.tenant_id AND d.id=c.edition_id
        WHERE c.app_id=%s AND c.tenant_id=%s ORDER BY c.course""",
            actor.scope,
        )
        if pilot_access.allowed(actor, m["course"])
    ]
    enrollments = [
        {**choice(eid, manifest, stage), "requiredCapabilities":
            list(dict.fromkeys([*manifest["requiredCapabilities"], *(["mastery.v1"] if executor == "deeptutor" else [])]))}
        for eid, manifest, stage, executor in db.execute(
            """SELECT e.id,coalesce(d.manifest,p.manifest),e.stage,e.executor
        FROM learning_enrollments e LEFT JOIN learning_editions d ON (e.app_id,e.tenant_id,e.edition_id)=(d.app_id,d.tenant_id,d.id)
        LEFT JOIN learning_previews p ON (e.app_id,e.tenant_id,e.subject_id,e.edition_id)=(p.app_id,p.tenant_id,p.subject_id,p.id)
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND e.activated AND coalesce(d.manifest,p.manifest) IS NOT NULL
        ORDER BY (SELECT max(seq) FROM learning_events WHERE enrollment=e.id) DESC""",
            actor.owner,
        )
    ]
    teachers = [
        {"id": key, "name": teacher_names.get(key, "Преподаватель")}
        for (key,) in db.execute(
            """SELECT subject_id FROM accounts
        WHERE app_id=%s AND tenant_id=%s AND NOT revoked AND 'review'=ANY(grants) ORDER BY subject_id""",
            actor.scope,
        )
    ]
    return {
        "courses": courses,
        "enrollments": enrollments,
        "teachers": teachers,
        "version": len(enrollments),
    }


def feedback(db, sid):
    if not sid:
        return [], None
    rows = db.execute(
        """SELECT DISTINCT ON (o.criterion) d.revision,d.decision,d.status,d.reason
        FROM learning_observations o JOIN decision_revisions d ON d.observation=o.id WHERE o.submission=%s
        ORDER BY o.criterion,d.revision DESC""",
        (sid,),
    ).fetchall()
    result = []
    for _, item, status, reason in rows:
        result.append(
            {
                "criterionId": item["criterionId"],
                "revision": item["revision"],
                "part": item["part"],
                "status": item["level"] if status == "current" else status,
                "reason": reason,
                "assistance": item["assistance"],
            }
        )
    return result, max((r[0] for r in rows), default=None)


def draft(db, a):
    if not a["work_revision"]:
        return None
    row = work.one(
        db,
        "SELECT * FROM learning_work WHERE attempt=%s AND revision=%s",
        (a["id"], a["work_revision"]),
    )
    return {
        "parts": row["parts"],
        "attachmentIds": list(row["attachments"]),
        "attachments": list(row["attachments"].values()),
        "confirmed": row["confirmed"],
        "revision": row["revision"],
    }


def material(actor, eid, pid, offset):
    with connect() as db:
        e, ed, a, step = session.context(db, actor, eid)
        session.policy(db, actor, step)
        if not db.execute(
            "SELECT 1 FROM learning_presentations WHERE attempt=%s AND placement=%s",
            (a["id"], pid),
        ).fetchone():
            raise Failure()
        p = ed["manifest"]["placements"][pid]
        if e["stage"] in {"observe", "paused", "consent"} or e["frozen"]:
            raise Failure(409, "paused")
    with gateway(actor) as lib:
        item = lib.read(p, offset)
    with connect() as db:
        now = work.owner(db, actor, eid)
        work.check(now["version"] == e["version"])
        session.policy(db, actor, step)
    return {
        "format": p["format"],
        "content": item.get("text") or item.get("url") or item["data"],
        "nextOffset": item.get("nextOffset"),
    }


def lesson(actor, eid, variants, titles=None):
    with connect() as db:
        e, ed, a, step = session.context(db, actor, eid)
        method = session.policy(db, actor, step)
        settings = profiles.load(db, actor)
        profiles.teacher_revision(db, actor, e["teacher"])
        state = e["state"]
        m = ed["manifest"]
        plan = ed["compiled"][state["step"]]
        placements = {key: m["placements"][key] for key in plan["placements"]}
        prompt = placements[state["prompt"]]
        meeting = state["meeting"]
    projection = profiles.prepare(
        actor, e["teacher"], settings, course=m["course"], session=meeting
    )
    active = e["stage"] not in {"paused", "complete"} and not e["frozen"]
    visible = {}
    if active:
        with gateway(actor, subscribe=True) as lib:
            sub = lib.subscription
            visible = lib.inspect(placements)
            if not visible[state["prompt"]]:
                raise Failure(409, "paused")
            question = lib.client.call(
                "read",
                {
                    "ref": prompt["resource"],
                    "role": prompt["role"],
                    "purpose": prompt["purpose"],
                    "format": prompt["format"],
                },
            )
    with connect() as db:
        fresh = work.owner(db, actor, eid)
        work.check(fresh["version"] == e["version"] and fresh["frozen"] == e["frozen"])
        a = work.active(db, e, state["attempt"])
        if active and e["stage"] in {"answer", "observe"}:
            session.show(db, actor, e, ed, a, state["prompt"])
            for pid, p in placements.items():
                if visible.get(pid):
                    subscription.track(db, actor, sub, eid + "." + pid, "placement", p)
        delivery = profiles.choose(
            db,
            actor,
            e["teacher"],
            course=m["course"],
            session=meeting,
            projection=projection,
        )
        sid = state.get("submission")
        results, decision = feedback(db, sid)
        materials = [
            {
                "id": pid,
                "format": p["format"],
                "role": p["role"],
                "title": (titles or {}).get(
                    p["resource"]["objectId"], p["resource"]["objectId"]
                ),
                "language": p["language"],
                "reason": "Материал содержит помощь"
                if p["assists"]
                else "Материал занятия",
            }
            for pid, p in placements.items()
            if pid != state["prompt"] and visible.get(pid)
        ]
        notes = [
            {"placement": pid, "position": pos, "kind": kind, "text": text}
            for pid, pos, kind, text in db.execute(
                "SELECT placement,position,kind,own_text FROM learning_notes WHERE enrollment=%s ORDER BY created",
                (eid,),
            )
        ]
        instructions = [state["reason"]]
        if e["frozen"]:
            instructions.append(
                "Работа сохранена. До сверки при переносе сдача приостановлена. Обновите занятие позже."
            )
        if e["stage"] == "consent":
            instructions.append(
                "Подсказка раскроет часть решения. Перейти в тренировку? Исходная работа сохранится."
            )
        elif e["stage"] == "review":
            instructions.append(
                "Нужно уточнение. Работа сохранена, отрицательной оценки нет."
            )
        elif active:
            instructions.append(
                method.learner
                if delivery.values.get("length") == "compact"
                else method.learner + " Сохраняйте черновик по мере работы."
            )
        if active and e["stage"] == "answer":
            if delivery.values.get("questions") == "none":
                instructions = [state["reason"], "Кратко, без дополнительных вопросов."]
            if (
                delivery.values.get("start") == "example"
                and materials
                and a["mode"] == "training"
            ):
                instructions.append("Можно начать с примера в материалах занятия.")
            reasons = {
                "request": "ваша просьба на этом занятии",
                "agreement": "ваша договорённость с преподавателем",
                "memory": "сохранённое предпочтение",
                "profile": "настройка профиля",
                "teacher": "стиль преподавателя",
                "preference": "ваша настройка",
            }
            sources = list(
                dict.fromkeys(
                    reasons[k] for k in delivery.reasons.values() if k in reasons
                )
            )
            if sources:
                instructions.append("На подачу влияет " + ", ".join(sources) + ".")
        coords = []
        if active:
            public = variants.get(a["variant"], {})
            if public.get("points") and public["text"] == question["text"]:
                points = public["points"]
                coords = [
                    list(pair) for pair in zip(points["t"], points["x"], strict=True)
                ]
        return {
            "version": e["version"],
            "generation": e["generation"],
            "attemptId": a["id"],
            "enrollmentId": eid,
            "stepId": a["step"],
            "subjectType": a["subject_type"],
            "mode": a["mode"],
            "title": m["title"],
            "prompt": question["text"] if active and e["stage"] != "observe" else "",
            "instructions": instructions,
            "teacherId": e["teacher"],
            "phase": e["stage"],
            "remaining": state["remaining"],
            "actions": session.allowed(e, a, step),
            "materials": materials,
            "assistance": a["assistance"],
            "work": draft(db, a),
            "submissionId": sid,
            "decisionRevision": decision,
            "feedback": results,
            "coordinates": coords,
            "criteria": {cid: m["criteria"][cid]["action"] for cid in step["criteria"]},
            "course": m["course"],
            "view": step["view"],
            "variant": a["variant"],
            "notes": notes,
            "method": method.name,
            "stepNumber": _graph(m).index(a["step"]) + 1,
            "totalSteps": len(m["steps"]),
        }


def note(db, actor, eid, version, data):
    e = work.owner(db, actor, eid)
    work.check(e["version"] == version)
    _, ed, a, _ = session.context(db, actor, eid)
    pid = data["placement"]
    if not db.execute(
        "SELECT 1 FROM learning_presentations WHERE attempt=%s AND placement=%s",
        (a["id"], pid),
    ).fetchone():
        raise Failure()
    ref = ed["manifest"]["placements"][pid]["resource"]
    key = uid()
    db.execute(
        "INSERT INTO learning_notes(id,enrollment,placement,ref,position,kind,own_text) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (key, eid, pid, Jsonb(ref), data["position"], data["kind"], data["text"]),
    )
    return {"resourceId": key, "version": work.event(db, e, "note", {"id": key})}


def shelf(db, actor):
    """Only previously presented training resources. No copied protected text."""
    items = []
    for aid, eid, pid, ref in db.execute(
        """SELECT DISTINCT ON (a.enrollment,p.placement)
       p.attempt,a.enrollment,p.placement,p.resource FROM learning_presentations p
       JOIN learning_attempts a ON a.id=p.attempt JOIN learning_enrollments e ON e.id=a.enrollment
       WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND e.activated AND a.mode='training'
       AND p.placement<>a.evaluation_ref ORDER BY a.enrollment,p.placement,p.shown DESC""",
        actor.owner,
    ):
        notes = [
            {"placement": pid, "position": position, "kind": kind, "text": text}
            for position, kind, text in db.execute(
                "SELECT position,kind,own_text FROM learning_notes WHERE enrollment=%s AND placement=%s AND ref=%s ORDER BY created",
                (eid, pid, Jsonb(ref)),
            )
        ]
        items.append(
            {
                "id": aid,
                "enrollmentId": eid,
                "title": ref["objectId"],
                "placement": pid,
                "version": ref["revision"],
                "notes": notes,
            }
        )
    return {"items": items}


def again(actor, aid, pid, offset):
    with connect() as db:
        row = work.one(
            db,
            """SELECT e.id,p.resource,a.step,a.context,e.edition_id FROM learning_presentations p
        JOIN learning_attempts a ON a.id=p.attempt JOIN learning_enrollments e ON e.id=a.enrollment
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND p.attempt=%s
        AND p.placement=%s AND p.placement<>a.evaluation_ref AND a.mode='training'""",
            (*actor.owner, aid, pid),
        )
        from . import publication

        edition = row["context"].get("editionId", row["edition_id"])
        ed = publication.edition(db, actor, edition)
        session.policy(db, actor, ed["manifest"]["steps"][row["step"]])
        p = ed["manifest"]["placements"][pid]
        work.check(row["resource"] == p["resource"])
        if db.execute(
            """SELECT 1 FROM learning_enrollments e JOIN learning_attempts a ON e.id=a.enrollment
            WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND NOT a.closed
            AND a.mode<>'training' AND e.stage NOT IN ('complete','feedback')""",
            actor.owner,
        ).fetchone():
            raise Failure(409, "paused")
    with gateway(actor) as lib:
        item = lib.read(p, offset)
    return {
        "format": p["format"],
        "content": item.get("text") or item.get("url") or item["data"],
        "nextOffset": item.get("nextOffset"),
    }
