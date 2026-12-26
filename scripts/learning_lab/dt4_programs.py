"""New immutable synthetic sources and editions for live tool selection.

These inputs never replace an already published resource or edition.
"""
import json
from copy import deepcopy
from pathlib import Path

from services.courses.learning.methods import Support

from . import programs

FIXTURE = Path("KnowledgeBase/SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json")


def sources():
    fixture = json.loads(FIXTURE.read_text())
    original = programs.variants()
    result = {"F2": original["F2-ruler"]["points"], "F4": original["F4-ruler"]["points"]}
    for example in fixture["examples"]:
        item = example["generatedExample"]
        if item["kind"] == "motion.candidate":
            result[item["id"].split("@")[0]] = {k: item[k] for k in ("t", "x")}
    return {name: {"kind": "motion.linear", "units": ["s", "m"], **values}
            for name, values in result.items()}


def source_text(data):
    pairs = ", ".join(f"({t}; {x})" for t, x in zip(data["t"], data["x"], strict=True))
    return ("Движение по прямой. Пары (время в секундах; координата в метрах) "
            + pairs + ". Между точками координата меняется линейно.")


def extra_docs():
    docs = []
    for name, data in sources().items():
        docs.append(programs._base("tool-" + name, "Движение · " + name, "resource") | {
            "format": "text", "asset": programs._asset(source_text(data)), "fragments": [],
            "dependencies": [programs.ref("source-K")],
        })
    return docs


def probes():
    # Each independent task has its own data. None is a copy of a teaching
    # source, even when the same teacher chooses a different representation.
    return {
        "physics-intro": {"diagnostic": ([0, 1, 3, 5], [2, 7, 7, 4]),
                          "probe": ([0, 2, 5, 8], [1, 8, 8, 3])},
        "physics-9": {"diagnostic": ([0, 1, 4, 7], [3, 8, 8, 1]),
                      "probe": ([0, 3, 5, 9], [2, 9, 9, 4]),
                      "transfer": ([0, 2, 6, 9], [7, 3, 3, 10])},
    }


def probe_id(course, step):
    return "dt4-" + course + "-" + step


def probe_docs():
    docs = []
    for course, steps in probes().items():
        for step, (t, x) in steps.items():
            ident = probe_id(course, step)
            data = {"kind": "motion.linear", "units": ["s", "m"], "t": t, "x": x}
            question = ("Укажи интервал покоя и весь путь. Объясни ответ с единицами."
                        if course == "physics-intro" else
                        "Найди остановки, путь, проекцию перемещения и среднюю путевую скорость. "
                        "Объясни расчёт и укажи единицы.")
            text = source_text(data) + " " + question
            docs.append(programs._base(ident, "Самостоятельная проба · " + step, "resource") | {
                "format": "quiz", "asset": programs._asset(text), "fragments": [], "dependencies": [],
                "observedAction": text, "evaluation": {"key": json.dumps({"t": t, "x": x})},
            })
    return docs


def research_editions():
    result = deepcopy(programs.mastery_programs())
    for course, manifest in result.items():
        manifest["edition"] += "-dt4-research"
        if course == "mobile-appsec":
            continue
        for step in probes()[course]:
            ident = probe_id(course, step)
            task = manifest["steps"][step]
            task["variant"] = {"id": ident, "revision": 1}
            manifest["placements"][task["placements"][0]]["resource"] = programs.ref(ident)
        goal, unit, step = ("observe", "K1", "explain") if course == "physics-intro" else ("read", "K1", "explain")
        for source in ("F2", "F4", "G6", "G9"):
            pid = "tool-" + source
            manifest["placements"][pid] = {
                "goal": goal, "knowledge": programs.ref(unit), "resource": programs.ref(pid),
                "language": "ru", "role": "example", "format": "text", "purpose": "teach",
                "mandatory": False, "alternatives": [], "assists": [],
            }
            manifest["steps"][step]["placements"].append(pid)
    return list(result.values())


def editions():
    # The pilot retains the reviewed independent tasks and their novelty
    # rules. Research-only tool data never becomes a teaching placement here.
    alternatives = programs.mastery_programs(seen={"F2"})
    result = [alternatives["physics-intro"], alternatives["physics-9"],
              *programs.mastery_programs().values()]
    for manifest in result:
        manifest["edition"] += "-dt4"
    return result


def families():
    return programs.families() | {
        probe_id(course, step): probe_id(course, step)
        for course, steps in probes().items() for step in steps
    }


def supports(manifest):
    approved = programs.supports(manifest)
    teaching = {"tool-" + key for key in sources()}
    assessment = {probe_id(course, step): ("ruler" if course == "physics-intro" else "graph")
                  for course, steps in probes().items() for step in steps}
    for pid, p in manifest["placements"].items():
        ident = p["resource"]["objectId"]
        if p["resource"] != programs.ref(ident):
            continue
        if ident in teaching and p["format"] == "text":
            approved[pid] = Support(frozenset({"example"}))
        elif ident in assessment and p["format"] == "quiz":
            approved[pid] = Support(frozenset({"assess"}), views=frozenset({assessment[ident]}))
    return approved


def install(instance, *, research=False):
    from .bootstrap import bootstrap
    from .library import client, provision
    from .library import install as install_library

    env = bootstrap(instance)
    provision(env)
    with client(env, "editor") as editor:
        docs = [*programs.materials(), *extra_docs(), *probe_docs()] if research else programs.materials()
        install_library(editor, research_editions() if research else editions(), docs)
    return env


def publish(env, *, research=False):
    from services.courses.http.auth import authorize
    from services.courses.learning.library import Library
    from services.courses.learning.publication import prepare
    from services.courses.learning.publication import publish as release
    from services.courses.storage import connect

    from .fixtures import seed
    from .library import client

    actor = seed()["actors"]["learner"]
    with client(env, "courses", "learner") as reader:
        library = Library(reader, supports)
        for manifest in research_editions() if research else editions():
            preview = prepare(manifest, library, families=families(),
                              capabilities=manifest["requiredCapabilities"])
            if not preview.ready:
                raise ValueError((manifest["course"], preview.gaps))
            with connect() as db:
                editor = authorize(db, actor["app_id"], actor["tenant_id"], "author", 1)
                row = db.execute("""SELECT version FROM learning_courses
                    WHERE app_id=%s AND tenant_id=%s AND course=%s""",
                    (*editor.scope, manifest["course"])).fetchone()
                ident = release(db, editor, preview, expected=row[0] if row else 0,
                                fingerprint=preview.fingerprint, mastery_executor=True)
                print(manifest["course"], ident[:12], "проверено")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", required=True)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--research", action="store_true")
    args = parser.parse_args()
    if args.research and args.instance != "dt4-tests":
        parser.error("Research editions require the isolated dt4-tests instance")
    env = install(args.instance, research=args.research)
    if args.publish:
        publish(env, research=args.research)
