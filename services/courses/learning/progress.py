"""Read-through evidence ledger. Decisions remain authoritative after a transfer.

No stored percentage, inferred grade or browser-provided evidence. A programme
switch references the original enrolment and its already submitted work. A
correction always follows the source observation, including for prior transfers.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from psycopg.rows import dict_row

from ..contracts import Failure
from ..http.auth import authorize, require
from .curriculum import compare_profiles, profile
from .port import Count, Id, Mode, Record, Version


class Proof(Record):
    enrollmentId: Id
    submissionId: Id
    attemptId: Id
    observationId: Id
    decisionRevision: Version
    criterionId: Id
    criterionRevision: Version
    variant: Id
    family: Id
    view: Id
    mode: Mode
    method: str
    recommended: list[Id]
    shown: list[Id]
    assistance: list[Id]
    level: Literal["unobserved", "incorrect", "partial", "complete"]
    observed: str
    expires: str | None
    reason: str
    status: Literal[
        "current",
        "superseded",
        "revoked",
        "disputed",
        "expired",
        "repeat",
        "assisted",
        "practice",
        "uncertain",
    ]
    accepted: bool


class SkillResult(Record):
    criterionId: Id
    criterionRevision: Version
    action: str
    mandatory: bool
    independent: bool
    confirmed: bool
    change: str
    nextStep: str
    mapping: list[str]
    history: list[Proof]


class GoalResult(Record):
    title: str
    requirementId: Id
    requirementRevision: Version
    mandatory: bool
    evidence: Literal["combined", "single-work"]
    criteria: list[SkillResult]
    confirmed: bool
    nextStep: str


class Comparison(Record):
    editionId: Id
    title: str
    context: str
    changed: list[str]
    goals: list[GoalResult]
    available: bool


class CourseProgress(Record):
    enrollmentId: Id
    version: Count
    teacherId: Id
    editionId: Id
    title: str
    context: str
    stage: str
    step: str
    reason: str
    completedSteps: Count
    totalSteps: Count
    goals: list[GoalResult]
    comparisons: list[Comparison]


class Progress(Record):
    asOf: str
    independentWorks: Count
    courses: list[CourseProgress]


@dataclass(frozen=True)
class RecordSet:
    enrollment: dict
    manifest: dict
    rows: list[dict]
    completed: int
    previous: dict


def _read(db, actor):
    """One snapshot for all decisions and exposures, restricted before grouping."""
    require(authorize(db, *actor.owner, actor.revision), "learn")
    query = """
    WITH owned AS (
        SELECT e.id,e.edition_id,e.teacher,e.version,e.stage,e.state,e.frozen,
          coalesce(d.manifest,p.manifest,pe.manifest) AS manifest,p.request->'observations' AS personal
        FROM learning_enrollments e LEFT JOIN learning_editions d
        ON (d.app_id,d.tenant_id,d.id)=(e.app_id,e.tenant_id,e.edition_id)
        LEFT JOIN learning_previews p ON (p.app_id,p.tenant_id,p.subject_id,p.id)=(e.app_id,e.tenant_id,e.subject_id,e.edition_id)
        LEFT JOIN learning_personal_editions pe ON (pe.app_id,pe.tenant_id,pe.subject_id,pe.id)=(e.app_id,e.tenant_id,e.subject_id,e.edition_id)
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.subject_id=%s AND e.activated AND coalesce(d.manifest,p.manifest,pe.manifest) IS NOT NULL
    ), attempts AS (
        SELECT a.id,a.enrollment,a.step,a.family,a.variant,a.variant_revision,a.mode,a.context,
        s.id AS submission,s.created AS observed,
        p.shown,least(p.first_shown,s.created) AS exposed
        FROM learning_attempts a JOIN owned e ON e.id=a.enrollment
        LEFT JOIN learning_submissions s ON s.attempt=a.id
        LEFT JOIN LATERAL (
            SELECT min(shown) AS first_shown,array_agg(placement ORDER BY shown,placement) AS shown
            FROM learning_presentations WHERE attempt=a.id
        ) p ON true
    ), exposures AS (
        SELECT *,coalesce(context->>'exposure',id) AS origin,
           min(exposed) OVER (PARTITION BY coalesce(context->>'exposure',id)) AS original_time FROM attempts
    ), ranked AS (
        SELECT *,dense_rank() OVER (PARTITION BY family ORDER BY original_time,origin) AS exposure
        FROM exposures
    )
    SELECT e.id,e.edition_id,e.teacher,e.version,e.stage,e.state,e.frozen,e.manifest,e.personal,
      (SELECT payload FROM learning_events
        WHERE enrollment=e.id AND kind='programme-confirmed' ORDER BY version LIMIT 1) AS previous,
      a.id AS attempt,a.step,a.family,a.variant,a.variant_revision,a.mode,a.context,a.shown,
      a.submission,a.observed,a.exposure,CASE WHEN a.context->>'editionId' IS NULL THEN e.manifest
        ELSE coalesce(od.manifest,op.manifest,personal.manifest) END AS source_manifest,
      o.id AS observation,o.criterion,o.revision AS criterion_revision,
      d.revision,d.decision,d.status,d.reason,
      max(d.revision) OVER (PARTITION BY o.id) AS latest
    FROM owned e LEFT JOIN ranked a ON a.enrollment=e.id
    LEFT JOIN learning_editions od ON (od.app_id,od.tenant_id,od.id)=(%s,%s,a.context->>'editionId')
    LEFT JOIN learning_previews op ON (op.app_id,op.tenant_id,op.subject_id,op.id)=(%s,%s,%s,a.context->>'editionId')
    LEFT JOIN learning_personal_editions personal
      ON (personal.app_id,personal.tenant_id,personal.subject_id,personal.id)=(%s,%s,%s,a.context->>'editionId')
    LEFT JOIN learning_observations o ON o.submission=a.submission
    LEFT JOIN decision_revisions d ON d.observation=o.id
    ORDER BY e.id,a.observed,a.submission,o.id,d.revision
    """
    data, steps = {}, {}
    with db.cursor(row_factory=dict_row) as cur:
        for row in cur.execute(query, (*actor.owner, *actor.scope, *actor.owner, *actor.owner)):
            eid = row["id"]
            if eid not in data:
                data[eid] = RecordSet(
                    {
                        k: row[k]
                        for k in (
                            "id",
                            "edition_id",
                            "teacher",
                            "version",
                            "stage",
                            "state",
                            "frozen",
                        )
                    },
                    row["manifest"],
                    [],
                    0,
                    (row["previous"] or {}) | {"personal": row["personal"] or []},
                )
                steps[eid] = set()
            if row["observation"]:
                data[eid].rows.append(row)
                steps[eid].add(row["step"])
    return {
        k: RecordSet(r.enrollment, r.manifest, r.rows, len(steps[k]), r.previous)
        for k, r in data.items()
    }


def _proof(row, source, target, now):
    value = row["decision"]
    context = row["context"]
    # A change in grading date never refreshes when the work was done.
    limits = [n for n in (source["validDays"], target["validDays"]) if n is not None]
    expires = row["observed"] + timedelta(days=min(limits)) if limits else None
    status = row["status"]
    if row["revision"] != row["latest"]:
        status = "superseded"
    elif status not in {"current", "revoked", "disputed"}:
        status = "uncertain"
    elif status == "current":
        if (value["uncertain"] or row["observed"] > now
                or row["criterion"] in context.get("uncertainAssistance", [])):
            status = "uncertain"
        elif expires and expires <= now:
            status = "expired"
        elif row["mode"] == "training":
            status = "practice"
        elif row["exposure"] != 1:
            status = "repeat"
        elif value["assistance"] and "unassisted" in (
            source["independence"],
            target["independence"],
        ):
            status = "assisted"
    method = context["method"]
    return Proof(
        enrollmentId=row["id"],
        submissionId=row["submission"],
        attemptId=row["attempt"],
        observationId=row["observation"],
        decisionRevision=row["revision"],
        criterionId=row["criterion"],
        criterionRevision=row["criterion_revision"],
        variant=row["variant"],
        family=row["family"],
        view=context["view"],
        mode=row["mode"],
        method=f"{method['id']} · {method['revision']}",
        recommended=context["recommended"],
        shown=row["shown"] or [],
        assistance=value["assistance"],
        level=value["level"],
        observed=row["observed"].isoformat(),
        expires=expires.isoformat() if expires else None,
        reason=row["reason"],
        status=status,
        accepted=status == "current" and value["level"] == "complete",
    )


def _mapped(source, target):
    old, new = source["profile"], target["profile"]
    return compare_profiles(
        old["id"],
        new["id"],
        source_revision=old["revision"],
        target_revision=new["revision"],
    )["rows"]


def _growth(history):
    observed = [
        p
        for p in history
        if p.status == "current" and not p.assistance and p.level != "unobserved"
    ]
    if not observed:
        return (
            "Нет самостоятельной пробы"
            if not any(p.status == "expired" for p in history)
            else "Нужно обновить подтверждение"
        )
    latest = observed[-1]
    if latest.mode == "transfer":
        return (
            "Перенос подтверждён" if latest.accepted else "Проверить в новых условиях"
        )
    if latest.mode == "review":
        return "Сохранено при повторении" if latest.accepted else "Вернуться к действию"
    earlier = [
        p for p in observed[:-1] if p.view == latest.view and p.family != latest.family
    ]
    if not earlier:
        return "Первое подтверждение" if latest.accepted else "Первая проба"
    if latest.accepted:
        return (
            "Подтверждено повторно"
            if earlier[-1].accepted
            else "После затруднения выполнено самостоятельно"
        )
    return (
        "После успеха возникло затруднение"
        if earlier[-1].accepted
        else "Требуется практика"
    )


def _skill(key, target, sources, now):
    binding = target["criteria"][key]
    history, mapping = [], []
    for record, rows, permitted in sources:
        if key not in rows:
            continue
        row = rows[key]
        mapping.extend(row["reasons"])
        allowed = [c["criterion"] for c in row["candidates"]]
        for item in record.rows:
            if permitted is not None and item["observation"] not in permitted:
                continue
            eligible = item["context"].get("eligibleCriteria")
            if eligible is not None and key not in eligible:
                continue
            source = item.get("source_manifest")
            if "source_manifest" not in item and item["context"].get("editionId") in (
                None, record.enrollment.get("edition_id")
            ):
                # In-memory legacy records carry the source in RecordSet.
                source = record.manifest
            if not source:
                continue
            origin = source["criteria"].get(item["criterion"])
            if (
                not origin
                or origin["criterion"] not in allowed
                or item["criterion_revision"] != origin["criterion"]["revision"]
            ):
                continue
            step = source["steps"].get(item["step"])
            context = item["context"]
            # Older or incomplete native attempts cannot establish the
            # presentation conditions required for a skill proof.
            if (not isinstance(context.get("view"), str)
                or not isinstance(context.get("method"), dict)
                or not {"id", "revision"} <= context["method"].keys()
                or not isinstance(context.get("recommended"), list)):
                continue
            composite = bool(item["context"].get("reviewStep") == item["step"]
                             and item["criterion"] in item["context"].get("eligibleCriteria", [])
                             and item["mode"] == "assessment"
                             and step and step["mode"] in {"assessment", "diagnostic", "transfer"})
            if (
                not step
                or item["criterion"] not in step["criteria"]
                or (item["mode"] != step["mode"] and not composite)
                or context["view"] != step["view"]
                or item["variant"] != step["variant"]["id"]
                or item["variant_revision"] != step["variant"]["revision"]
            ):
                continue
            history.append(_proof(item, origin, binding, now))
    history.sort(key=lambda p: (p.observed, p.submissionId, p.decisionRevision))
    confirmed = any(p.accepted for p in history)
    next_step = (
        "Можно перейти дальше."
        if confirmed
        else "Нужна самостоятельная проба на новом примере."
    )
    if confirmed and history[-1].status == "current" and not history[-1].accepted:
        next_step = "Сверьте последнее затруднение на новой пробе."
    return SkillResult(
        criterionId=key,
        criterionRevision=binding["criterion"]["revision"],
        action=binding["action"],
        mandatory=binding["mandatory"],
        independent=binding["independence"] == "unassisted",
        confirmed=confirmed,
        change=_growth(history),
        nextStep=next_step,
        mapping=list(dict.fromkeys(mapping)),
        history=history,
    )


def score(target, sources, now):
    """Only direct reviewed mappings. Join by actual submission, never family or course."""
    mapped = []
    for record, permitted in sources:
        rows = _mapped(record.manifest, target)
        mapped.append(
            (record, {(r["goal"], r["criterion"]["id"]): r for r in rows}, permitted)
        )
    result = []
    for gid, goal in target["goals"].items():
        available = [
            (r, {cid: m for (g, cid), m in rows.items() if gid == g}, p)
            for r, rows, p in mapped
        ]
        skills = [_skill(key, target, available, now) for key in goal["criteria"]]
        sets = [
            {p.submissionId for p in skill.history if p.accepted}
            for skill in skills
            if skill.mandatory
        ]
        complete = bool(sets) and all(sets)
        if (
            complete
            and goal["evidence"] == "single-work"
            and not set.intersection(*sets)
        ):
            complete = False
            next_step = (
                "Выполните все обязательные действия самостоятельно в одной работе."
            )
        elif not complete:
            next_step = "Проверить отдельно — " + " ".join(
                s.action for s in skills if s.mandatory and not s.confirmed
            )
        else:
            next_step = "Подтверждение действует."
        result.append(
            GoalResult(
                title=goal["title"],
                requirementId=goal["requirement"]["id"],
                requirementRevision=goal["requirement"]["revision"],
                mandatory=goal["mandatory"],
                evidence=goal["evidence"],
                criteria=skills,
                confirmed=complete,
                nextStep=next_step,
            )
        )
    return result


def _sources(data, current):
    yield current, None
    previous = current.previous
    prior = data.get(previous.get("previous"))
    permitted = set(previous.get("personal", []))
    if prior and prior.enrollment["edition_id"] == previous["edition"]:
        permitted.update(previous["observations"])
    for record in data.values():
        if record is not current and any(
            row["observation"] in permitted for row in record.rows
        ):
            yield record, permitted


def _context(manifest):
    ref = manifest["profile"]
    p = profile(ref["id"], ref["revision"])
    curriculum = manifest.get("curriculum")
    label = f"{p.title} · профиль {ref['revision']}"
    if curriculum:
        label += f" · {curriculum['id']} · программа {curriculum['revision']}"
    return label


def _changes(old, new):
    original = old["goals"]
    other = new["goals"]
    changes = [
        f"Добавлено — {g['title']}" for k, g in other.items() if k not in original
    ]
    changes.extend(
        f"Исключено — {g['title']}" for k, g in original.items() if k not in other
    )
    changes.extend(
        f"Изменено — {g['title']}"
        for k, g in other.items()
        if k in original and g != original[k]
    )
    if old["steps"] != new["steps"]:
        changes.append(f"Шагов в маршруте — {len(old['steps'])} → {len(new['steps'])}.")
    return changes or ["Требования остались прежними."]


def _suitable(previous, target, compiled, seen):
    if previous["edition_id"] == target["id"] or previous["frozen"]:
        return False
    return not any(
        step["mode"] != "training" and compiled[key]["family"] in seen
        for key, step in target["manifest"]["steps"].items()
    )


def _accepted(goals):
    for goal in goals:
        for skill in goal.criteria:
            for item in skill.history:
                if item.accepted:
                    yield skill, item


def _targets(db, actor):
    """Published courses and owned, selectable personal previews only."""
    from . import pilot_access, previews

    with db.cursor(row_factory=dict_row) as cur:
        published = cur.execute(
            """SELECT d.id,d.manifest,d.compiled FROM learning_courses c
            JOIN learning_editions d ON (d.app_id,d.tenant_id,d.id)=(c.app_id,c.tenant_id,c.edition_id)
            WHERE c.app_id=%s AND c.tenant_id=%s ORDER BY c.course""", actor.scope,
        ).fetchall()
        personal = cur.execute(
            """SELECT p.id,p.manifest,p.compiled FROM learning_previews p
            WHERE p.app_id=%s AND p.tenant_id=%s AND p.subject_id=%s
              AND p.id LIKE 'personal-%%' AND p.compiled IS NOT NULL
              AND (p.report->>'publishable')::boolean
              AND NOT EXISTS (SELECT 1 FROM learning_intent_previews i WHERE i.preview=p.id)
            ORDER BY p.id""", actor.owner,
        ).fetchall()
    result = []
    for target in [*published, *personal]:
        if not pilot_access.allowed(actor, target["manifest"]["course"]):
            continue
        if target["id"].startswith("personal-"):
            try:
                previews.check(db, actor, target["id"])
            except Failure:
                continue
        result.append(target)
    return result


def report(db, actor):
    from .session import seen

    data = _read(db, actor)
    now = datetime.now(UTC)
    courses = []
    works = set()
    exposed = seen(db, actor)
    published = _targets(db, actor)
    for current in data.values():
        e, m = current.enrollment, current.manifest
        goals = score(m, _sources(data, current), now)
        works.update(item.submissionId for _, item in _accepted(goals))
        comparisons = []
        for target in published:
            n = target["manifest"]
            if (
                target["id"] == e["edition_id"]
                or n["steps"][n["entry"]]["type"] != m["steps"][m["entry"]]["type"]
            ):
                continue
            comparisons.append(
                Comparison(
                    editionId=target["id"],
                    title=n["title"],
                    context=_context(n),
                    changed=_changes(m, n),
                    goals=score(n, [(current, None)], now),
                    available=_suitable(e, target, target["compiled"], exposed),
                )
            )
        courses.append(
            CourseProgress(
                enrollmentId=e["id"],
                editionId=e["edition_id"],
                version=e["version"],
                teacherId=e["teacher"],
                title=m["title"],
                context=_context(m),
                stage=e["stage"],
                step=e["state"].get("step", ""),
                reason=e["state"].get("reason", ""),
                completedSteps=current.completed,
                totalSteps=len(m["steps"]),
                goals=goals,
                comparisons=comparisons,
            )
        )
    return Progress(
        asOf=now.isoformat(), independentWorks=len(works), courses=courses
    ).model_dump()


def confirm(db, actor, previous_id, version, edition_id, teacher, capabilities):
    """Caller wraps this in session.receipt. Old attempt remains untouched."""
    from . import session, work

    old = work.owner(db, actor, previous_id)
    work.check(old["version"] == version)
    from .publication import edition

    target = (
        edition(db, actor, edition_id)
        if edition_id.startswith("personal-")
        else work.one(
            db,
            """SELECT d.id,d.manifest,d.compiled FROM learning_courses c
        JOIN learning_editions d ON (d.app_id,d.tenant_id,d.id)=(c.app_id,c.tenant_id,c.edition_id)
        WHERE c.app_id=%s AND c.tenant_id=%s AND d.id=%s FOR SHARE OF c""",
            (*actor.scope, edition_id),
        )
    )
    current = _read(db, actor)[previous_id]
    m, n = current.manifest, target["manifest"]
    work.check(m["steps"][m["entry"]]["type"] == n["steps"][n["entry"]]["type"])
    if not _suitable(old, target, target["compiled"], session.seen(db, actor)):
        raise Failure(409, "incomplete_mapping")
    goals = score(n, [(current, None)], datetime.now(UTC))
    new = session.enrollment(db, actor, edition_id, teacher, capabilities)
    linked = set()
    for skill, item in _accepted(goals):
        linked.add(item.observationId)
        db.execute(
            """INSERT INTO learning_credits(observation,revision,enrollment,criterion)
        VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (item.observationId, item.decisionRevision, new["id"], skill.criterionId),
        )
    work.event(
        db,
        new,
        "programme-confirmed",
        {
            "previous": previous_id,
            "edition": old["edition_id"],
            "observations": sorted(linked),
        },
    )
    return new


def evidence(db, actor, manifest):
    """Authorized candidates for a requested preview, not an automatic program switch."""
    from .authoring import Evidence
    from .catalog.profiles import Ref

    records = _read(db, actor).values()
    goals = score(manifest, [(r, None) for r in records], datetime.now(UTC))
    seen = set()
    for skill, item in _accepted(goals):
        key = (item.observationId, skill.criterionId)
        if key not in seen:
            seen.add(key)
            yield Evidence(
                Ref(**manifest["profile"]),
                Ref(skill.criterionId, skill.criterionRevision),
                item.submissionId,
                f"{item.observationId}:{item.decisionRevision}",
                datetime.fromisoformat(item.observed),
                independent=not item.assistance,
            )
