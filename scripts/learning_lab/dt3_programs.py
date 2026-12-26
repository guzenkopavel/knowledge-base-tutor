"""Small synthetic programmes and alternative obligations for consent tests."""

from copy import deepcopy

from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.curriculum import bindings

from .programs import _Course, mastery_programs, ref


def support(manifest, goal, resource, unit, step):
    pid = "support-" + goal
    manifest["placements"][pid] = {
        "goal": goal, "knowledge": ref(unit), "resource": ref(resource),
        "language": "ru", "role": "example", "format": "text", "purpose": "teach",
        "mandatory": False, "alternatives": [], "assists": [],
    }
    manifest["steps"][step]["placements"].append(pid)


def school(curriculum="eng-science"):
    if isinstance(curriculum, Ref):
        if curriculum.revision != 1:
            raise ValueError("Unknown curriculum revision")
        curriculum = curriculum.id
    if curriculum not in {"eng-science", "eng-school"}:
        raise ValueError("Unknown curriculum")
    c = _Course("physics-9", "ks3", "distance-graph")
    m = c.manifest
    m.update(bindings("science-ks3", curriculum=Ref(curriculum)))
    suffix = "-school" if curriculum == "eng-school" else ""
    m.update(course="science-ks3", edition="science-ks3-dt3" + suffix, title="Science · KS3 · Motion")
    c.step("diagnostic", "M6", "dt3-distance-a", "read", "K1", 4, "read", mode="diagnostic",
           difficulty="read", criteria=["stop"])
    c.step("read", "M4", "dt3-distance-a", "read", "K1", 4, "speed", criteria=["stop"])
    c.step("speed", "M4", "dt3-distance-a", "average", "K5", 4, "transfer", criteria=["mean-speed"])
    c.step("transfer", "M6", "dt3-distance-b", "average", "K5", 5, "@finish",
           mode="transfer", criteria=["stop", "mean-speed"])
    support(m, "read", "study-dt3-distance", "K1", "read")
    support(m, "average", "study-physics-9-average", "K5", "speed")
    return m


def flexible_motion(graph=False):
    c = _Course("physics-9", "flex", "graph")
    m = c.manifest
    m.pop("curriculum", None)
    m.update(bindings("physics-9-flex", 2 if graph else 1))
    m.update(course="physics-9-flex", edition="physics-9-flex-dt3" + ("-graph" if graph else ""),
             title="Физика · гибкий маршрут" + (" · чтение графика" if graph else ""),
             outcomePolicy="learner_consent")
    if graph:
        c.step("diagnostic", "M6", "F1-graph", "read", "K1", 4, "measure",
               mode="diagnostic", criteria=["stop"])
    c.step("measure" if graph else "diagnostic", "M6", "F2-graph", "measure", "K2", 4, "practice",
           mode="diagnostic", criteria=["distance"])
    c.step("practice", "M4", "F3-graph", "measure", "K2", 4, "transfer", criteria=["distance"])
    c.step("transfer", "M6", "F4-graph", "average", "K5", 5, "@finish",
           mode="transfer", criteria=["mean-speed"])
    support(m, "measure", "study-physics-9-measure", "K2", "practice")
    # The same reviewed text can be shown in a separate training step.
    c.step("speed", "M4", "F3-graph", "average", "K5", 4, "transfer", criteria=["mean-speed"])
    m["steps"]["practice"]["transitions"]["success"] = "speed"
    support(m, "average", "study-physics-9-average", "K5", "speed")
    if graph:
        c.step("read", "M4", "F3-graph", "read", "K1", 4, "measure", criteria=["stop"])
        m["steps"]["diagnostic"]["transitions"]["success"] = "read"
        support(m, "read", "study-physics-9-read", "K1", "read")
    return m


def flexible_appsec(notification=False):
    m = deepcopy(mastery_programs()["mobile-appsec"])
    m.update(bindings("mobile-appsec-flex", 2 if notification else 1))
    m.update(course="mobile-appsec-flex",
             edition="mobile-appsec-flex-dt3" + ("-notification" if notification else ""),
             title="Mobile AppSec · гибкий маршрут" + (" · уведомления" if notification else ""),
             outcomePolicy="learner_consent")
    if notification:
        for step in m["steps"].values():
            step["criteria"] = ["notification-visibility" if c == "visibility" else c for c in step["criteria"]]
        for key in ("proposal", "example", "practice", "transfer"):
            step = m["steps"][key]
            step["variant"] = Ref("dt3-notification-check" if key == "transfer" else "dt3-notification").wire()
            step["criteria"] = ["notification-visibility"]
            prompt = m["placements"][step["placements"][0]]
            prompt["resource"] = ref(step["variant"]["id"])
            step["placements"] = step["placements"][:1]
            if key in {"example", "practice"}:
                step["method"] = Ref("M4").wire()
                step["help"] = "hint"
        m["placements"]["support-privacy"]["resource"] = ref("study-dt3-notification")
        m["steps"]["example"]["placements"].append("support-privacy")
        defense = m["steps"]["defense"]
        defense.update(method=Ref("M6").wire(), mode="assessment", help="clarify",
                       criteria=["authorship", "justification"])
        m["placements"][defense["placements"][0]].update(role="assess", purpose="assess")
        defense["placements"] = defense["placements"][:1]
        m["steps"]["homework"]["criteria"] = ["retention"]
        m["steps"]["homework"]["transitions"]["difficulty"] = "@pause"
        for goal, source, following in (("retain", "diagnostic", "proposal"), ("dispatch", "defense", "homework")):
            key = "teach-" + goal
            prompt = deepcopy(m["placements"][m["steps"][source]["placements"][0]])
            prompt.update(role="practice", purpose="teach")
            pid = key + "-prompt"
            m["placements"][pid] = prompt
            step = deepcopy(m["steps"]["practice"])
            step.update(method=Ref("M4").wire(), mode="training", help="hint",
                        variant=deepcopy(m["steps"][source]["variant"]),
                        criteria=["retention"] if goal == "retain" else ["authorship", "justification"],
                        placements=[pid, "support-" + goal])
            step["transitions"].update(success=following, difficulty="@pause")
            m["steps"][key] = step
        m["steps"]["diagnostic"]["transitions"].update(success="teach-retain", difficulty="teach-retain")
        m["steps"]["defense"]["transitions"]["success"] = "teach-dispatch"
        used = {p for step in m["steps"].values() for p in step["placements"]}
        m["placements"] = {k: p for k, p in m["placements"].items() if k in used}
    return m


def programs():
    return {"science-ks3": school(), "physics-9-flex": flexible_motion(),
            "mobile-appsec-flex": flexible_appsec()}


def candidate(course):
    if course == "physics-9-flex":
        return flexible_motion(graph=True)
    if course == "mobile-appsec-flex":
        return flexible_appsec(notification=True)
    raise ValueError("No consent-based alternative")
