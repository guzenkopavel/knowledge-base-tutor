"""Courses inputs for the DeepTutor pilot, keeping legacy fixtures available."""

from . import dt3_programs, dt4_programs
from .programs import (
    BRIEF_APPROVAL,
    import_options,
    mastery_programs,
    seed,
    variants,
)

school = dt3_programs.school

__all__ = ["BRIEF_APPROVAL", "families", "import_options", "programs", "school", "seed", "supports", "variants"]


def programs(seen=frozenset()):
    return mastery_programs(seen=seen) | dt3_programs.programs()


families = dt4_programs.families
supports = dt4_programs.supports
