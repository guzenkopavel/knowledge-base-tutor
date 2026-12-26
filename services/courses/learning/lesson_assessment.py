"""Admission and freshness checks for reviewed independent lesson work."""

from psycopg.rows import dict_row

from ..storage import digest
from . import assistance, publication, tool_store, work
from . import tool_catalog as catalog
from .tool_sources import (
    ASSESSMENT_FAMILIES,
    ASSESSMENT_PLANS,
    ASSESSMENT_REVIEWED,
    AssessmentSources,
    assessment_plan,
    assessment_reference,
)


def _row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def review_step(manifest, placement):
    """Use the published composite task rubric, not the number of card fields."""
    matches = [
        (sid, step) for sid, step in manifest["steps"].items()
        if step["mode"] in {"assessment", "diagnostic", "transfer"}
        and placement in step["placements"]
        and step["variant"]["id"] == manifest["placements"][placement]["resource"]["objectId"]
    ]
    return matches[0] if len(matches) == 1 else (None, None)


def fresh_candidate(db, actor, placement, *, exclude=None):
    """Preflight across legacy presentations and catalog aliases.

    Creation and evaluation repeat the check under the semantic lock.
    """
    from . import session

    name = placement["resource"]["objectId"]
    if ASSESSMENT_FAMILIES.get(name) in session.seen(db, actor):
        return False
    ref = assessment_reference(placement)
    source = ASSESSMENT_REVIEWED[name][1]
    _, semantic = catalog.validate_source(ref, source)
    owner = digest(list(actor.owner))
    return not tool_store.reserved(db, owner, semantic, exclude)


def diagnostic_goals(db, actor, manifest, state, capabilities, guidance=None):
    """Return only goals with a currently authorized, fresh independent task."""
    from services.knowledge_library.auth import Failure as LibraryFailure

    from ..contracts import Failure

    default = assistance.goal_for(manifest, state)
    goals = {default} if default else set()
    if guidance:
        goals.update(g["goalId"] for g in guidance.get("eligibleGoals", []))
    if not goals or not capabilities:
        return []
    available = set()
    for p in manifest["placements"].values():
        goal = p["goal"]
        if (goal not in goals or goal in available or p["purpose"] != "assess"
                or not p["mandatory"] or p["assists"]):
            continue
        try:
            ref = assessment_reference(p)
            plan = ASSESSMENT_PLANS.get(p["resource"]["objectId"])
            if not plan or not catalog.supports(plan[1], capabilities):
                continue
            if not fresh_candidate(db, actor, p):
                continue
            if not any(assessment_plan(p, goal, c, plan[1])
                       for c in manifest["goals"][goal]["criteria"]):
                continue
            AssessmentSources(actor, p, "", ref, plan[1])(ref, "teach")
            available.add(goal)
        except (Failure, LibraryFailure, OSError, ValueError, KeyError):
            continue
    return [{"goalId": g, "title": manifest["goals"][g]["title"]} for g in sorted(available)]


def diagnostic_available(db, actor, manifest, state, capabilities, guidance=None):
    return bool(diagnostic_goals(db, actor, manifest, state, capabilities, guidance))


def native_point(state, goal):
    point = (state.get("pending_question") or {}).get("knowledge_point_id")
    return point if point and any(m.get("client_ref") == goal and any(
        p.get("id") == point for p in m.get("knowledge_points", [])
    ) for m in state.get("map", [])) else None


def transition(db, binding, command, row, state):
    """Verify the native result and the exact submitted work before opening assessment.

    The model selects an approved option. Only a new native question can bind
    that option to a new attempt; an existing card or a reply cannot upgrade it.
    """
    from .lesson_presentations import _resolver, _unpack

    ctx = row["context"]
    transition = ctx.get("transition")
    if not transition:
        return None
    b = _row(db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding,))
    e = _row(db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],))
    from .mastery_guard import _actor

    actor, _ = _actor(db, binding)
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    job = _row(
        db,
        "SELECT kind,payload FROM learning_mastery_commands WHERE id=%s AND binding=%s",
        (command, binding),
    )
    payload = job["payload"] if job and job["kind"] == "turn" else {}
    question = state.get("pending_question") or {}
    p = manifest["placements"].get(ctx.get("evaluationRef"))
    from .lesson_presentations import _authorized_goal

    selected_goal = _authorized_goal(db, actor, e, b, manifest,
        assistance.goal_for(manifest, (b["snapshot"] or {}).get("state") or {}), command, row["goal"])
    current_goal = assistance.goal_for(manifest, state)
    work.check(
        row["binding"] == binding
        and row["command"] == command
        and question.get("question_id")
        and not state.get("active_action")
        and selected_goal == row["goal"]
        and (current_goal == row["goal"] or native_point(state, row["goal"]))
        and p
        and p["purpose"] == "assess"
        and p["mandatory"]
        and not p["assists"]
        and p["goal"] == row["goal"]
        and row["criterion"] in manifest["goals"][row["goal"]]["criteria"]
        and e["stage"] != "paused"
        and not e["state"].get("meetingClosed")
        and not e["state"].get("changeBoundary")
    )
    private = _unpack(ctx)
    work.check(fresh_candidate(db, actor, p, exclude=row["instance"]))
    work.check(
        tool_store.independent(
            db,
            private,
            row["instance"],
            resolve=_resolver(actor, manifest, private),
            authorize=lambda *_: True,
        )
    )
    previous = transition.get("attempt")
    work.check(e["state"].get("attempt") == previous)
    if previous:
        attempt = work.active(db, e, previous)
        prior_question = transition.get("question")
        work.check(
            attempt["mode"] == "training"
            and attempt["context"].get("binding") == binding
            and payload.get("purpose") == "answer"
            and payload.get("attemptId") == previous
            and payload.get("question_id") == prior_question
            and prior_question
            and question["question_id"] != prior_question
            and payload.get("workRevision") == attempt["work_revision"] > 0
            and any(
                item.get("question_id") == prior_question
                for item in state.get("attempts", [])
            )
        )
    else:
        work.check(
            payload.get("purpose") == "diagnostic"
            and not ((b["snapshot"] or {}).get("state") or {}).get("pending_question")
        )
    sid, step = review_step(manifest, ctx["evaluationRef"])
    criteria = step["criteria"] if step else [row["criterion"]]
    return {
        "evaluationRef": ctx["evaluationRef"],
        "criterion": row["criterion"],
        "criteria": sorted(set(criteria) & set(manifest["criteria"])),
        "reviewStep": sid,
        "goal": row["goal"],
        "presentation": row["id"],
    }
