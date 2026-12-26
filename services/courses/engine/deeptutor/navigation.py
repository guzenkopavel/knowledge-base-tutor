"""Project verified Courses goals onto the unchanged native topic graph.

The caller supplies fresh, authorized guidance. This module never chooses a
goal or writes native mastery evidence.
"""

from .guard import GuardDenied


def eligible_points(guidance, topic, native_refs):
    if not guidance or "eligibleGoals" not in guidance:
        return {}
    # Older native paths can lack client references. Their own cursor remains
    # usable, but cross-goal navigation requires a verified mapping.
    if not native_refs or not any(ref.get("client_ref") for ref in native_refs.values()):
        return {}
    try:
        confirmed = set(guidance["confirmedGoals"])
        criteria = set(guidance["confirmedCriteria"]) | {
            item["criterionId"] for item in guidance["openCriteria"]
        }
        points = {p["id"]: p for m in topic["map"]["modules"] for p in m["knowledge_points"]}
        by_goal = {}
        for point, ref in native_refs.items():
            goal = ref["client_ref"]
            if point not in points or not goal or goal in by_goal:
                raise ValueError
            by_goal[goal] = point
        if not confirmed <= by_goal.keys():
            raise ValueError
        result = {}
        for entry in guidance["eligibleGoals"]:
            goal = entry["goalId"]
            prereqs = set(entry["prerequisites"])
            required = set(entry["criteria"])
            point = by_goal[goal]
            actual = set(points[point].get("prerequisite_ids", []))
            if (point in result or not required or not required <= criteria
                or not prereqs <= confirmed or actual != {by_goal[p] for p in prereqs}):
                raise ValueError
            result[point] = {**entry, "title": points[point].get("name", "")}
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise GuardDenied("lesson_navigation_mismatch") from exc
