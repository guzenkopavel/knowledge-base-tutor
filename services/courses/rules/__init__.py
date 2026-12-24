"""Course-independent entry points. Only explicitly registered policies are executable."""

from collections.abc import Callable
from dataclasses import dataclass

from . import request
from .feedback import request_feedback
from .request import request_intent as request_intent
from .request import reveals_request as reveals_request


@dataclass(frozen=True)
class ActivityPolicy:
    check: Callable
    intent: Callable
    reveals: Callable
    distinct: Callable
    material: Callable
    criteria: Callable
    feedback: Callable


POLICIES = {
    "request.v1": ActivityPolicy(
        request.evaluate,
        request.request_intent,
        request.reveals_fragment,
        request.distinct,
        request.discloses_material,
        request.validates_criteria,
        request_feedback,
    )
}


def evaluate(activity, text, assisted=False, criteria=None):
    return POLICIES[activity["type"]].check(activity, text, assisted, criteria)


def reveals_fragment(activity, text):
    policy = POLICIES.get(activity["type"])
    return not policy or policy.reveals(activity, text)


def next_activity(lesson: dict, current_id: str, excluded) -> dict | None:
    """Rotate after a failed attempt. Exclusions include all disclosed variants."""
    activities = lesson["activities"]
    start = next(i for i, a in enumerate(activities) if a["id"] == current_id) + 1
    return next(
        (a for a in activities[start:] + activities[:start] if a["id"] not in excluded),
        None,
    )


def next_unfinished(manifest, lesson, completed):
    """Only a full, independent, still-valid result completes a later lesson."""
    following = lesson["next"]
    for entry in manifest["lessons"]:
        if entry["id"] == following:
            if following not in completed:
                return entry
            following = entry["next"]
    return None


def decide_followup(manifest, lesson, task, excluded, credit, now, completed=()):
    """The published all-in-one completion rule requires all independent goals."""
    from datetime import timedelta

    if set(credit) == set(task["goals"]):
        following = next_unfinished(manifest, lesson, completed)
        candidate = (
            next((a for a in following["activities"] if a["id"] not in excluded), None)
            if following
            else None
        )
    else:
        candidate = next_activity(lesson, task["id"], excluded)
    due = {
        goal: (now + timedelta(days=3 if goal in credit else 1)).isoformat()
        for goal in task["goals"]
    }
    return (candidate["id"] if candidate else None), due


def after_review(lesson, excluded):
    """Return to the first independent variant in the affected lesson."""
    return next(
        (task["id"] for task in lesson["activities"] if task["id"] not in excluded),
        None,
    )
