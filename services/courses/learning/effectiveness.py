"""Internal author report for approved synthetic cohorts. Never a selection input."""

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Literal

from psycopg.rows import dict_row

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import Actor, connect, digest
from . import work
from .executor import gateway
from .port import Id, Record

# A disclosure floor for the closed synthetic lab only. No production threshold.
FLOOR = 5


class Study(Record):
    edition: Id
    step: Id
    placement: Id
    criterion: Id
    baseline: Literal["unknown", "incorrect", "partial", "complete"]
    assessment: Id
    transfer: Id | None = None
    review: Id | None = None


def consent(db, actor, enrollment, attempt, placement, *, allowed, feedback=None):
    """No implicit agreement from a like, a completed attempt, or a profile."""
    work.owner(db, actor, enrollment)
    if type(allowed) is not bool or feedback not in (
        None,
        "useful",
        "difficult",
        "declined",
    ):
        raise Failure(422, "invalid_input")
    if not db.execute(
        """
        INSERT INTO learning_effect_consent(attempt,placement,account_revision,allowed,feedback)
        SELECT p.attempt,p.placement,%s,%s,%s FROM learning_presentations p
        JOIN learning_attempts a ON a.id=p.attempt
        WHERE a.enrollment=%s AND p.attempt=%s AND p.placement=%s
        ON CONFLICT (attempt,placement) DO UPDATE SET account_revision=excluded.account_revision,
          allowed=excluded.allowed,feedback=excluded.feedback""",
        (
            actor.revision,
            allowed,
            feedback if allowed else None,
            enrollment,
            attempt,
            placement,
        ),
    ).rowcount:
        raise Failure()


def _read(db, actor, plan):
    require(authorize(db, *actor.owner, actor.revision), "publish")
    manifest = work.one(
        db,
        "SELECT manifest FROM learning_editions WHERE app_id=%s AND tenant_id=%s AND id=%s",
        (*actor.scope, plan.edition),
    )["manifest"]
    steps = manifest["steps"]
    for key, mode in (
        (plan.step, "training"),
        (plan.assessment, "assessment"),
        (plan.transfer, "transfer"),
        (plan.review, "review"),
    ):
        if key is None:
            continue
        step = steps.get(key)
        if not step or step["mode"] != mode or plan.criterion not in step["criteria"]:
            raise Failure(422, "invalid_input")
    if plan.placement not in steps[plan.step]["placements"]:
        raise Failure(422, "invalid_input")
    revision = manifest["criteria"][plan.criterion]["criterion"]["revision"]
    # Join directly to submissions. Credits in a second programme never create evidence.
    query = """
    WITH exposures AS (
        SELECT e.id,e.subject_id,c.account_revision,c.feedback,a.id AS exposure,p.shown,
               p.resource,p.method,p.assistance AS embedded,a.assistance->%(criterion)s AS help,
               a.context->'recommended' AS recommended
        FROM learning_effect_consent c
        JOIN learning_presentations p USING(attempt,placement)
        JOIN learning_attempts a ON a.id=p.attempt
        JOIN learning_enrollments e ON e.id=a.enrollment
        JOIN accounts u USING(app_id,tenant_id,subject_id)
        WHERE e.app_id=%(app)s AND e.tenant_id=%(tenant)s AND e.edition_id=%(edition)s
        AND NOT e.frozen AND NOT u.revoked AND 'learn'=ANY(u.grants)
        AND c.allowed AND c.account_revision=u.revision AND a.step=%(step)s
        AND a.mode='training' AND p.placement=%(placement)s AND a.criteria->>%(criterion)s=%(revision)s
        AND NOT EXISTS (SELECT 1 FROM learning_method_blocks b
            WHERE b.app_id=e.app_id AND b.tenant_id=e.tenant_id
            AND b.method=p.method->>'id' AND b.revision::text=p.method->>'revision')
    )
    SELECT x.*, a.id AS attempt,a.step,a.mode,a.family,a.variant,a.variant_revision,
           a.context->'method' AS actual_method,s.created AS submitted,o.id AS observation,
           d.revision,d.status,d.decision,
           ARRAY(SELECT placement FROM learning_presentations WHERE attempt=a.id ORDER BY shown,placement) AS used,
           EXISTS(SELECT 1 FROM learning_attempts old
             JOIN learning_enrollments oe ON oe.id=old.enrollment
             WHERE oe.app_id=%(app)s AND oe.tenant_id=%(tenant)s AND oe.subject_id=x.subject_id
             AND old.family=a.family AND old.id<>a.id AND old.created<a.created
             AND (EXISTS (SELECT 1 FROM learning_presentations WHERE attempt=old.id)
             OR EXISTS (SELECT 1 FROM learning_submissions WHERE attempt=old.id))) AS familiar
    FROM exposures x JOIN learning_attempts a ON a.enrollment=x.id
    LEFT JOIN learning_submissions s ON s.attempt=a.id
    LEFT JOIN learning_observations o ON o.submission=s.id AND o.criterion=%(criterion)s AND o.revision=%(revision)s::int
    LEFT JOIN LATERAL (SELECT revision,status,decision FROM decision_revisions
        WHERE observation=o.id ORDER BY revision DESC LIMIT 1) d ON true
    ORDER BY x.shown,x.exposure,a.created,a.id
    """
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            query,
            dict(
                app=actor.app,
                tenant=actor.tenant,
                revision=str(revision),
                **plan.model_dump(),
            ),
        ).fetchall()
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["exposure"]].append(row)
    return manifest, grouped


def _result(row):
    value = row["decision"]
    if (
        not value
        or row["status"] != "current"
        or row["familiar"]
        or value["assistance"]
        or value["uncertain"]
        or value["level"] == "unobserved"
    ):
        return None
    return value["level"]


def _sample(rows, manifest, plan):
    first = rows[0]
    training = next(r for r in rows if r["attempt"] == first["exposure"])
    if (
        first["resource"] != manifest["placements"][plan.placement]["resource"]
        or first["method"] != manifest["steps"][plan.step]["method"]
    ):
        return None
    start = first["shown"]
    before = [
        r
        for r in rows
        if r["submitted"]
        and r["submitted"] < start
        and r["observation"]
        and r["mode"] != "training"
    ]
    baseline = _result(before[-1]) if before else None
    if (baseline or "unknown") != plan.baseline:
        return None
    context = (
        None if not before else before[-1]["step"],
        tuple(training["used"]),
        tuple(first["recommended"]),
        tuple(sorted(first["embedded"])),
        tuple(sorted(first["help"] or [])),
        digest(first["method"]),
        digest(first["resource"]),
    )
    outcomes = {}
    assessed = None
    for key in ("assessment", "transfer", "review"):
        target = getattr(plan, key)
        result = None
        if target:
            step = manifest["steps"][target]
            for row in rows:
                if (
                    row["step"] != target
                    or not row["submitted"]
                    or row["submitted"] <= start
                ):
                    continue
                if key == "review" and (
                    not outcomes.get("assessment")
                    or assessed is None
                    or not timedelta(days=1)
                    <= row["submitted"] - assessed
                    <= timedelta(days=45)
                ):
                    continue
                if key == "assessment":
                    assessed = row["submitted"]
                # A later success must not replace the first observed attempt.
                if (
                    row["mode"] == step["mode"]
                    and row["actual_method"] == step["method"]
                    and row["variant"] == step["variant"]["id"]
                    and row["variant_revision"] == step["variant"]["revision"]
                ):
                    level = _result(row)
                    result = None if level is None else level == "complete"
                break
        outcomes[key] = result
    return context, outcomes, first["feedback"]


def _metric(values):
    checked = sum(v is not None for v in values)
    if checked < FLOOR:
        return {"state": "insufficient"}
    return {
        "state": "observed",
        "eligible": len(values),
        "checked": checked,
        "succeeded": sum(v is True for v in values),
        "unknown": len(values) - checked,
    }


def _aggregate(samples):
    if len(samples) < FLOOR:
        return {"state": "insufficient" if samples else "unmeasured"}
    feedback = Counter(f for _, f in samples if f)
    return {
        "state": "descriptive",
        "learners": len(samples),
        "usability": {f: n for f, n in feedback.items() if n >= FLOOR},
        "assessment": _metric([o["assessment"] for o, _ in samples]),
        "transfer": _metric([o["transfer"] for o, _ in samples]),
        "review": _metric([o["review"] for o, _ in samples if o["assessment"] is True]),
    }


def summary(actor, plan: Study, *, access=gateway):
    """Read immutable publication and latest decisions twice around owner checks."""
    with connect() as db:
        manifest, groups = _read(db, actor, plan)
    samples = defaultdict(list)
    seen = set()
    for rows in groups.values():
        first = rows[0]
        subject = first["subject_id"]
        if subject in seen:
            continue
        seen.add(subject)
        sample = _sample(rows, manifest, plan)
        if not sample:
            continue
        owner = Actor(
            *actor.scope, subject, frozenset(["learn"]), first["account_revision"]
        )
        used = {pid for row in rows for pid in row["used"]}
        placements = {pid: manifest["placements"][pid] for pid in used}
        # Notifications can be missed. A positive result is never cached.
        with access(owner) as library:
            visible = library.inspect(placements)
        if not all(visible.get(pid) for pid in used):
            continue
        context, outcomes, feedback = sample
        samples[context].append((outcomes, feedback))
    with connect() as db:
        work.check(_read(db, actor, plan) == (manifest, groups))
    # No arbitrary filters or intersections. Mixed presentations are incomparable.
    if len(samples) > 1:
        result = {
            "state": "insufficient"
            if sum(map(len, samples.values())) < FLOOR
            else "incomparable"
        }
    else:
        result = _aggregate(next(iter(samples.values()), []))
    return {
        "admission": "publication-only",
        "edition": plan.edition,
        "step": plan.step,
        "placement": plan.placement,
        "role": manifest["placements"][plan.placement]["role"],
        "language": manifest["placements"][plan.placement]["language"],
        "criterion": plan.criterion,
        "criterionRevision": manifest["criteria"][plan.criterion]["criterion"][
            "revision"
        ],
        "method": manifest["steps"][plan.step]["method"],
        "reviewWindowDays": [1, 45],
        "attribution": "material-and-method",
        "causal": False,
        "ranking": False,
        "baseline": plan.baseline,
        "growth": "unknown" if plan.baseline == "unknown" else "observed-only",
        "outcomes": result,
    }
