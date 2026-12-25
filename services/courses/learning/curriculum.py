"""Local curricula and immutable requirement bindings for the Courses compiler.

Only reviewed static data enter publication. Comparisons identify possible reuse;
the evidence projection must still authorize the learner and check actual work.
"""

from itertools import accumulate, pairwise
from math import isfinite

from .catalog.profiles import (
    INTRO_JOURNEY,
    MAPPINGS,
    PROFILES,
    PROGRAMMES,
    Profile,
    Programme,
    Ref,
)


def profile(profile_id: str, revision: int = 1) -> Profile:
    for item in PROFILES:
        if item.ref == Ref(profile_id, revision):
            return item
    raise ValueError("unknown profile revision")


def school_options(
    territory: str, year: str, subject: str, *, programme: Ref | None = None
):
    """Match exact local names. No locale, inferred country or global year conversion."""
    options = []
    for item in PROGRAMMES:
        if (
            territory not in item.territories
            or item.subject != subject
            or programme is not None
            and item.ref != programme
        ):
            continue
        stage = item.system.stage(year)
        if item.applicable_years and year not in item.applicable_years:
            continue
        for placement in item.placements:
            if placement.stage is not None and placement.stage != stage:
                continue
            if placement.years and year not in placement.years:
                continue
            options.append(
                {
                    "curriculum": item.ref.wire(),
                    "system": item.system.id,
                    "territories": list(item.territories),
                    "source": item.source,
                    "subject": item.subject,
                    "coverage": placement.coverage,
                    "profile": placement.profile.wire(),
                    "status": "demonstration",
                    "stage": placement.stage,
                    "years": list(placement.years),
                    "due": placement.due,
                    "recommended": placement.recommended,
                }
            )
    # General study is a separate choice, never a curriculum match.
    return {
        "options": options,
        "needsChoice": len(options) > 1,
        "general": INTRO_JOURNEY.ref.wire()
        if not options and subject in ("Science", "Физика")
        else None,
    }


def _programme(target: Profile, curriculum: Ref | None) -> Programme | None:
    if target.kind != "school":
        if curriculum is not None:
            raise ValueError("general profile does not assert curriculum alignment")
        return None
    options = [
        item
        for item in PROGRAMMES
        if (curriculum is None or item.ref == curriculum)
        and any(p.profile == target.ref for p in item.placements)
    ]
    if len(options) != 1:
        raise ValueError("choose an applicable programme revision")
    return options[0]


def bindings(profile_id: str, revision: int = 1, *, curriculum: Ref | None = None):
    """Return fresh manifest.v2 fields. Source grades stay on the role, never the learner."""
    target = profile(profile_id, revision)
    programme = _programme(target, curriculum)
    goals, criteria = {}, {}
    for goal_id, requirement in target.goals:
        goals[goal_id] = {
            "title": requirement.title,
            "requirement": requirement.ref.wire(),
            "mandatory": requirement.mandatory,
            "criteria": [c.ref.id for c in requirement.criteria],
            "evidence": requirement.evidence,
            "prerequisites": list(requirement.prerequisites),
            "recommended": list(requirement.recommended),
        }
        for criterion in requirement.criteria:
            value = {
                "criterion": criterion.ref.wire(),
                "action": criterion.action,
                "mandatory": criterion.mandatory,
                "independence": criterion.independence,
                "validDays": criterion.valid_days,
            }
            if criteria.setdefault(criterion.ref.id, value) != value:
                raise ValueError("incompatible criterion bindings")
    result = {"profile": target.ref.wire(), "goals": goals, "criteria": criteria}
    if programme:
        result["curriculum"] = programme.ref.wire()
    return result


def validate_bindings(manifest: dict) -> None:
    """After schema validation, reject silent substitutions of requirements or programme."""
    selected = manifest["profile"]
    curriculum = Ref(**manifest["curriculum"]) if "curriculum" in manifest else None
    expected = bindings(selected["id"], selected["revision"], curriculum=curriculum)
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise ValueError(f"profile mismatch: {key}")


def compare_profiles(
    source: str, target: str, *, source_revision: int = 1, target_revision: int = 1
):
    """Compare pinned educational contexts before enrolment. No transitive or reverse inference."""
    old = profile(source, source_revision)
    new = profile(target, target_revision)
    existing = {(req.ref, c.ref) for _, req in old.goals for c in req.criteria}
    mappings = [
        m
        for m in MAPPINGS
        if m.source_profile == old.ref
        and m.target_profile == new.ref
        and (m.source_requirement, m.source_criterion) in existing
    ]
    rows = []
    for goal_id, requirement in new.goals:
        for criterion in requirement.criteria:
            candidates, reasons = [], []
            if old.ref == new.ref:
                candidates.append(
                    {
                        "requirement": requirement.ref.wire(),
                        "criterion": criterion.ref.wire(),
                    }
                )
            for item in mappings:
                if (item.target_requirement, item.target_criterion) != (
                    requirement.ref,
                    criterion.ref,
                ):
                    continue
                reasons.append(item.basis)
                if item.reviewed:
                    candidates.append(
                        {
                            "requirement": item.source_requirement.wire(),
                            "criterion": item.source_criterion.wire(),
                        }
                    )
            rows.append(
                {
                    "goal": goal_id,
                    "requirement": requirement.ref.wire(),
                    "criterion": criterion.ref.wire(),
                    "action": criterion.action,
                    "mandatory": requirement.mandatory and criterion.mandatory,
                    "evidence": requirement.evidence,
                    "validDays": criterion.valid_days,
                    "independence": criterion.independence,
                    "candidates": candidates,
                    "reasons": reasons,
                    "next": "check-evidence" if candidates else "probe",
                }
            )
    return {"source": old.ref.wire(), "target": new.ref.wire(), "rows": rows}


def presentation(points: dict, view: str) -> dict:
    """Project the same piecewise linear motion without exposing x on the path axis."""
    t, x = points["t"], points["x"]
    if (
        len(t) != len(x)
        or len(t) < 2
        or not all(type(v) in (int, float) and isfinite(v) for v in (*t, *x))
        or any(b <= a for a, b in pairwise(t))
    ):
        raise ValueError("invalid samples")
    if view == "distance-graph":
        values = list(accumulate((abs(b - a) for a, b in pairwise(x)), initial=0))
        axis = "s"
    elif view in ("graph", "ruler"):
        values, axis = list(x), "x"
    else:
        raise ValueError("unsupported motion view")
    return {
        "view": view,
        "time": "t, с",
        "axis": f"{axis}, м",
        "interpolation": "linear",
        "points": [[a, b] for a, b in zip(t, values)],
    }
