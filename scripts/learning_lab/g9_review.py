"""Separate synthetic G9 assessment and fresh recheck edition for AC-123."""

from copy import deepcopy

from services.courses.learning.methods import Support

from . import dt4_programs, programs

RESOURCE = "pilot-g9-graph"
COURSE = "physics-9-g9-review"


def edition():
    m = deepcopy(programs.mastery_programs(seen={"F2"})["physics-9"])
    m.update(course=COURSE, edition=COURSE + "-1", title="Физика · разбор G9")
    for step in m["steps"].values():
        step["module"] = COURSE
    # The replacement is a new independently reviewed case. The original
    # F4 resource remains a separate fresh task for the later recheck.
    original = m["steps"]["transfer"]
    recheck = deepcopy(original)
    recheck["lesson"] = "recheck"
    recheck["placements"] = ["recheck-prompt"]
    m["placements"]["recheck-prompt"] = deepcopy(m["placements"]["transfer-prompt"])
    m["steps"]["recheck"] = recheck
    original["variant"] = programs.Ref(RESOURCE).wire()
    original["transitions"]["success"] = "recheck"
    m["placements"]["transfer-prompt"]["resource"] = programs.ref(RESOURCE)
    return m


def document():
    data = dt4_programs.sources()["G9"]
    text = (dt4_programs.source_text(data) + " Найди остановки, путь, проекцию перемещения "
            "и среднюю путевую скорость. Объясни расчёт и укажи единицы.")
    import json

    return programs._base(RESOURCE, "Самостоятельная проба G9", "resource") | {
        "rights": ["discover", "store", "display", "review", "assess", "evaluate"],
        "format": "quiz", "asset": programs._asset(text), "fragments": [],
        "dependencies": [], "observedAction": text,
        "evaluation": {"key": json.dumps({"t": data["t"], "x": data["x"]})},
    }


def supports(manifest):
    result = programs.supports(manifest)
    result["transfer-prompt"] = Support(frozenset({"assess"}), views=frozenset({"graph"}))
    result["recheck-prompt"] = Support(frozenset({"assess"}), views=frozenset({"graph"}))
    return result


def families():
    return programs.families() | {RESOURCE: "G9"}
