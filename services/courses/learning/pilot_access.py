"""Admission for the explicitly scoped local F1 pilot edition."""

import json
import os

COURSE = "physics-f6-f1-assessment"
RETURN_COURSES = {"physics-f9-return-f2", "physics-f9-return-f4"}


def school_source_allowed(actor, course):
    """Pilot alternatives require an explicit selection through progress."""
    return course not in {COURSE, *RETURN_COURSES} and allowed(actor, course)


def allowed(actor, course):
    if course not in {COURSE, *RETURN_COURSES}:
        return True
    try:
        owner = json.loads(os.environ.get("COURSES_PILOT_F1_OWNER", "null"))
        owners = json.loads(os.environ.get("COURSES_PILOT_F1_OWNERS", "[]"))
        f4_owner = json.loads(os.environ.get("COURSES_PILOT_F9_F4_OWNER", "null"))
    except (TypeError, ValueError):
        return False
    def valid(value):
        return isinstance(value, list) and len(value) == 3 and all(
            isinstance(part, str) and bool(part.strip()) for part in value
        )

    if not isinstance(owners, list) or not all(valid(item) for item in owners):
        return False
    return ((valid(owner) and owner == list(actor.owner)) or list(actor.owner) in owners
            or (course == "physics-f9-return-f4" and valid(f4_owner) and f4_owner == list(actor.owner)))
