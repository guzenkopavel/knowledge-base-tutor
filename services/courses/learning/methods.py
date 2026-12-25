"""Semantic pass after manifest schema validation, before publication.

The caller supplies trusted per-placement review and source-family data. A
published plan never authorizes delivery: recheck availability and method
revocations before every use.
"""

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

from .catalog.methods import METHODS, Method
from .catalog.profiles import Ref

HELP = ("none", "clarify", "hint", "solution")


class MethodConflict(ValueError):
    def __init__(self, step, code, field):
        self.step, self.code, self.field = step, code, field
        super().__init__(f"steps.{step}.{field}: {code}")


@dataclass(frozen=True)
class Support:
    """Trusted facts about one resolved fragment including its derivatives.

    discloses and cases use independent task families, not translated variant IDs.
    Empty views means representation-independent. The caller omits unreviewed
    resources rather than guessing whether a fragment reveals an answer.
    """

    roles: frozenset[str]
    assists: frozenset[str] = frozenset()
    discloses: frozenset[str] = frozenset()
    views: frozenset[str] = frozenset()
    available: bool = True
    cases: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CompiledStep:
    method: Method
    placements: tuple[str, ...]
    family: str
    exposures: frozenset[str]
    substitutes: tuple[Method, ...]


def find_methods(*, action=None, phase=None, revoked=frozenset()):
    return tuple(
        m
        for m in METHODS
        if m.ref not in revoked
        and (action is None or m.action == action)
        and (phase is None or m.phase == phase)
    )


def resolve_method(step: CompiledStep, *, revoked: frozenset[Ref]) -> Method | None:
    """None requires a pause. Only explicit, compiled substitutes are eligible."""
    return next(
        (m for m in (step.method, *step.substitutes) if m.ref not in revoked), None
    )


def _graph(manifest):
    """Only a difficulty self-edge may repeat, bounded by a nonrenewable counter."""
    steps = manifest["steps"]
    entry = manifest["entry"]
    if entry not in steps:
        raise MethodConflict(entry, "unknown_entry", "entry")
    order = TopologicalSorter()
    for key, step in steps.items():
        order.add(key)
        for event, target in step["transitions"].items():
            field = f"transitions.{event}"
            if target == "@pause":
                continue
            if target == "@finish":
                if event != "success":
                    raise MethodConflict(key, "finish_without_success", field)
                continue
            if target not in steps:
                raise MethodConflict(key, "unknown_step", field)
            if event == "difficulty" and target == key and step["maxRepeats"] > 0:
                continue
            order.add(target, key)
    try:
        keys = tuple(order.static_order())
    except CycleError as exc:
        raise MethodConflict(exc.args[1][0], "unbounded_cycle", "transitions") from None

    # A pause is resumable; a branch whose only possible exit is a pause is a dead end.
    completes = {"@finish"}
    for key in reversed(keys):
        if steps[key]["transitions"]["success"] not in completes:
            raise MethodConflict(key, "dead_end", "transitions.success")
        completes.add(key)
    return keys


def _select(key, step, placements, resources, method):
    selected, shown, cases = [], set(), set()
    supported = scaffold = False
    for primary in step["placements"]:
        if primary not in placements:
            raise MethodConflict(key, "unknown_placement", "placements")
        base = placements[primary]
        for pid in (primary, *base["alternatives"]):
            item = placements.get(pid)
            if not item or item["goal"] != base["goal"] or item["role"] != base["role"]:
                raise MethodConflict(
                    key, "incompatible_alternative", f"placements.{pid}"
                )
            support = resources.get(pid)
            if (
                not support
                or not support.available
                or item["role"] not in support.roles
            ):
                continue
            if support.views and step["view"] not in support.views:
                continue
            if method.independent and (
                item["role"] != "assess"
                or item["purpose"] != "assess"
                or item["assists"]
                or support.assists
                or support.discloses
            ):
                raise MethodConflict(key, "disclosure", f"placements.{pid}")
            if support.discloses and step["help"] != "solution":
                raise MethodConflict(key, "disclosure", f"placements.{pid}")
            if not support.assists.issubset(item["assists"]):
                raise MethodConflict(key, "unmarked_help", f"placements.{pid}.assists")
            if item["assists"] and HELP.index(step["help"]) < HELP.index("hint"):
                raise MethodConflict(key, "help_limit", f"placements.{pid}.assists")
            if item["role"] in method.resource_roles and item["format"] != "link":
                supported = True
                cases.update(support.cases)
                scaffold |= bool(set(item["assists"]).intersection(step["criteria"]))
            selected.append(pid)
            shown.update(support.discloses)
            break
        else:
            if base["mandatory"]:
                raise MethodConflict(key, "missing_resource", f"placements.{primary}")
    if not supported or (method.requires_scaffold and not scaffold):
        raise MethodConflict(key, "missing_support", "placements")
    if method.min_cases > 1 and len(cases) < method.min_cases:
        raise MethodConflict(key, "missing_contrast", "placements")
    return tuple(selected), frozenset(shown)


def _check_method(key, step, ref, revoked):
    method = next((m for m in METHODS if m.ref == ref), None)
    if not method or ref in revoked:
        raise MethodConflict(key, "method_unavailable", "method")
    if step["mode"] not in method.modes:
        raise MethodConflict(key, "incompatible_mode", "mode")
    if not 0 <= step["maxRepeats"] <= method.repeat_limit:
        raise MethodConflict(key, "repeat_limit", "maxRepeats")
    if method.action == "trace" and step["help"] != "solution":
        raise MethodConflict(key, "help_limit", "help")
    if HELP.index(step["help"]) > HELP.index(method.help_limit):
        raise MethodConflict(key, "help_limit", "help")
    return method


def compile_methods(
    manifest: dict,
    *,
    resources: dict[str, Support],
    families: dict[str, str],
    revoked: frozenset[Ref] = frozenset(),
    substitutes: dict[str, tuple[Ref, ...]] | None = None,
    seen: frozenset[str] = frozenset(),
) -> dict[str, CompiledStep]:
    """Compile every branch. Only explicit success carries an independent probe.

    At a join, union previous exposures and intersect guaranteed probes. This
    handles divergent histories without enumerating every path through the DAG.
    """
    for gid, goal in manifest["goals"].items():
        if not manifest["criteria"].keys() >= set(goal["criteria"]):
            raise MethodConflict(manifest["entry"], "unknown_criterion", f"goals.{gid}")
    required = {
        cid
        for goal in manifest["goals"].values()
        if goal["mandatory"]
        for cid in goal["criteria"]
        if manifest["criteria"][cid]["mandatory"]
        and manifest["criteria"][cid]["independence"] == "unassisted"
    }
    entry = manifest["entry"]
    exposed, guaranteed, plan = {entry: set(seen)}, {entry: set()}, {}
    for key in _graph(manifest):
        if key not in exposed:
            raise MethodConflict(key, "unreachable", "transitions")
        step = manifest["steps"][key]
        if not manifest["criteria"].keys() >= set(step["criteria"]):
            raise MethodConflict(key, "unknown_criterion", "criteria")
        method = _check_method(key, step, Ref(**step["method"]), revoked)
        family = families.get(step["variant"]["id"])
        if not family:
            raise MethodConflict(key, "unreviewed_variant", "variant")
        if method.independent and family in exposed[key]:
            raise MethodConflict(key, "known_variant", "variant")
        selected, shown = _select(key, step, manifest["placements"], resources, method)
        alternatives = []
        for ref in (substitutes or {}).get(key, ()):
            candidate = _check_method(key, step, ref, revoked)
            if (
                method.action != candidate.action
                or method.independent != candidate.independent
            ):
                raise MethodConflict(key, "incompatible_substitute", "method")
            _select(key, step, manifest["placements"], resources, candidate)
            alternatives.append(candidate)
        plan[key] = CompiledStep(
            method, selected, family, shown | {family}, tuple(alternatives)
        )

        for event, target in step["transitions"].items():
            if target in ("@pause", key):
                continue
            probes = guaranteed[key].copy()
            if event == "success" and method.independent:
                probes.update(step["criteria"])
            if target == "@finish":
                missing = required - probes
                if missing:
                    raise MethodConflict(
                        key, "missing_probe", f"criteria.{min(missing)}"
                    )
                continue
            exposed.setdefault(target, set()).update(exposed[key] | plan[key].exposures)
            guaranteed.setdefault(target, probes.copy()).intersection_update(probes)
    return plan


def transition(
    manifest: dict, step_id: str, outcome: str, remaining: int
) -> tuple[str, int]:
    """Compute a move within a compiled plan. A pause leaves the current budget intact."""
    current = manifest["steps"][step_id]
    if type(remaining) is not int or not 0 <= remaining <= current["maxRepeats"]:
        raise MethodConflict(step_id, "invalid_budget", "maxRepeats")
    if outcome not in {"success", "difficulty", "decline", "pause"}:
        raise MethodConflict(step_id, "unknown_outcome", "transitions")
    target = current["transitions"][outcome]
    if target == step_id:
        if remaining:
            return step_id, remaining - 1
        target = current["transitions"]["exhausted"]
    if target in {"@finish", "@pause"}:
        return target, remaining
    return target, manifest["steps"][target]["maxRepeats"]
