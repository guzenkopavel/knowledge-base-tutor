"""Synthetic, explicitly attributed signals only. No access to assessment writes."""

from dataclasses import dataclass
from datetime import UTC, datetime

from psycopg.rows import dict_row

from ...contracts import Failure
from ...storage import U
from ..catalog.profiles import PROFILES
from .preferences import load, teacher_revision

SKILLS = frozenset(goal.skill for profile in PROFILES for _, goal in profile.goals)


@dataclass(frozen=True)
class Signal:
    """Supplied by the authorized contact adapter, never an HTTP learner request."""

    source: str
    contact: str
    teacher: str
    author: tuple[str, str, str]
    skill: str
    permitted: bool
    kind: str = "final_user_statement"


def enqueue(db, actor, signal: Signal):
    settings = load(db, actor, write=True)
    if (
        settings.mode == "learning"
        or not settings.personalization
        or signal.permitted is not True
        or signal.author != actor.owner
        or signal.kind != "final_user_statement"
        or signal.skill not in SKILLS
        or not signal.source
        or not signal.contact
    ):
        return False
    revision = teacher_revision(db, actor, signal.teacher)
    inserted = db.execute(
        """INSERT INTO learning_hypotheses
         (app_id,tenant_id,subject_id,source,contact,teacher,consent,account_revision,
          teacher_revision,skill,state,offer)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending','none') ON CONFLICT DO NOTHING""",
        (
            *actor.owner,
            signal.source,
            signal.contact,
            signal.teacher,
            settings.consent,
            actor.revision,
            revision,
            signal.skill,
        ),
    )
    return bool(inserted.rowcount)


def complete(db, actor, signal: Signal):
    """Compare the renewed source authority, original pair and current consent."""
    settings = load(db, actor, write=True)
    if (
        settings.mode == "learning"
        or not settings.personalization
        or actor.owner != signal.author
    ):
        return False
    if signal.permitted is not True or signal.kind != "final_user_statement":
        withdraw(db, actor, signal.source)
        return False
    revision = teacher_revision(db, actor, signal.teacher)
    updated = db.execute(
        f"""UPDATE learning_hypotheses SET state='active',offer=%s,revision=revision+1
         WHERE {U} AND source=%s AND contact=%s AND teacher=%s AND skill=%s
         AND consent=%s AND account_revision=%s AND teacher_revision=%s AND state='pending'""",
        (
            "pending" if settings.mode == "proactive" else "none",
            *actor.owner,
            signal.source,
            signal.contact,
            signal.teacher,
            signal.skill,
            settings.consent,
            actor.revision,
            revision,
        ),
    )
    return bool(updated.rowcount)


def hypotheses(db, actor, teacher):
    settings = load(db, actor)
    if settings.mode == "learning" or not settings.personalization:
        return []
    revision = teacher_revision(db, actor, teacher)
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            f"""SELECT source,contact,skill,offer,revision FROM learning_hypotheses
            WHERE {U} AND teacher=%s AND state='active' AND account_revision=%s AND teacher_revision=%s
            ORDER BY source""",
            (*actor.owner, teacher, actor.revision, revision),
        ).fetchall()


def offer(db, actor, teacher, *, contact, source, projection, course):
    settings = load(db, actor, write=True)
    if (
        settings.mode != "proactive"
        or not settings.personalization
        or projection is None
        or not projection.initiative
        or projection.expires <= datetime.now(UTC)
        or projection.consumed
        or projection.binding
        != (
            *actor.owner,
            actor.revision,
            teacher,
            settings.version,
            course,
            contact,
            "initiative",
        )
    ):
        return False
    projection.consumed = True
    revision = teacher_revision(db, actor, teacher)
    return bool(
        db.execute(
            f"""UPDATE learning_hypotheses SET offer='shown',revision=revision+1
        WHERE {U} AND teacher=%s AND contact=%s AND source=%s AND consent=%s
        AND account_revision=%s AND teacher_revision=%s AND state='active' AND offer='pending'""",
            (
                *actor.owner,
                teacher,
                contact,
                source,
                settings.consent,
                actor.revision,
                revision,
            ),
        ).rowcount
    )


def respond(db, actor, source, expected, action, *, skill=None):
    load(db, actor, write=True)
    if (
        action not in ("decline", "correct", "dismiss")
        or action == "correct"
        and skill not in SKILLS
    ):
        raise Failure(422, "invalid_input")
    row = db.execute(
        f"""UPDATE learning_hypotheses SET revision=revision+1,
        state=CASE WHEN %s='dismiss' THEN 'dismissed' ELSE state END,
        skill=coalesce(%s,skill),offer=%s
        WHERE {U} AND source=%s AND revision=%s AND state='active'""",
        (
            action,
            skill if action == "correct" else None,
            "declined" if action == "decline" else "cancelled",
            *actor.owner,
            source,
            expected,
        ),
    )
    if not row.rowcount:
        raise Failure(409, "version_conflict")


def withdraw(db, actor, source):
    load(db, actor, write=True)
    db.execute(
        f"""UPDATE learning_hypotheses SET state='revoked',skill=NULL,offer='cancelled',
        revision=revision+1 WHERE {U} AND source=%s AND state<>'revoked'""",
        (*actor.owner, source),
    )
