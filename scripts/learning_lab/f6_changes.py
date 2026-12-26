"""Isolated synthetic F6 editions for outcome-policy acceptance checks."""

import os
import re
from copy import deepcopy

from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.curriculum import bindings

from .programs import mastery_programs, ref


def editions(*, fixed=False):
    base = deepcopy(mastery_programs()["physics-intro"])
    base.update(bindings("physics-intro-flex"))
    base.update(course="physics-intro-flex", edition="intro-flex-ruler" + ("-fixed" if fixed else ""),
                title="Физика 6 · остановка и путь", outcomePolicy="fixed" if fixed else "learner_consent")
    base["requiredCapabilities"] = ["motion.v1", "ruler"]

    graph = deepcopy(base)
    graph.update(bindings("physics-intro-flex", 2))
    graph["edition"] = "intro-flex-graph" + ("-fixed" if fixed else "")
    graph["requiredCapabilities"].append("graph")
    # The new goal has its own independent assessment. The original ruler
    # work and its exact criteria remain part of the published programme.
    practice = deepcopy(graph["steps"]["explain"])
    practice.update(view="graph", variant=Ref("F1-graph").wire(), criteria=["graph-stop"])
    prompt = deepcopy(graph["placements"][practice["placements"][0]])
    prompt.update(goal="read", resource=ref("F1-graph"))
    support = deepcopy(graph["placements"]["support-observe"])
    support.update(goal="read", resource=ref("study-physics-9-read"))
    graph["placements"].update({"graph-practice-prompt": prompt, "graph-support": support})
    practice["placements"] = ["graph-practice-prompt", "graph-support"]
    assessment = deepcopy(graph["steps"]["probe"])
    assessment.update(view="graph", variant=Ref("bridge-graph").wire(), criteria=["graph-stop"])
    check = deepcopy(graph["placements"][assessment["placements"][0]])
    check.update(goal="read", resource=ref("bridge-graph"))
    graph["placements"]["graph-check-prompt"] = check
    assessment["placements"] = ["graph-check-prompt"]
    graph["steps"]["graph-practice"] = practice
    graph["steps"]["graph-check"] = assessment
    graph["steps"]["probe"]["transitions"]["success"] = "graph-practice"
    practice["transitions"]["success"] = "graph-check"
    practice["transitions"].update(difficulty="@pause", decline="@pause")
    assessment["transitions"]["success"] = "@finish"

    supplement = deepcopy(base)
    supplement["edition"] = "intro-flex-graph-support" + ("-fixed" if fixed else "")
    supplement["requiredCapabilities"].append("graph")
    support_step = deepcopy(base["steps"]["explain"])
    support_step.update(view="graph", variant=Ref("F1-graph").wire())
    support_prompt = deepcopy(base["placements"][support_step["placements"][0]])
    support_prompt["resource"] = ref("F1-graph")
    support_step["placements"] = ["graph-support-prompt"]
    supplement["placements"]["graph-support-prompt"] = support_prompt
    supplement["steps"]["graph-support"] = support_step
    supplement["steps"]["explain"]["transitions"]["success"] = "graph-support"
    return base, graph, supplement


def acceptance_manifests():
    from . import dt3_programs

    fixed = []
    for manifest in (dt3_programs.flexible_appsec(),
                     dt3_programs.flexible_appsec(notification=True)):
        manifest["outcomePolicy"] = "fixed"
        manifest["edition"] += "-fixed"
        fixed.append(manifest)
    return [*editions(), *editions(fixed=True), dt3_programs.flexible_appsec(),
            dt3_programs.flexible_appsec(notification=True), *fixed]


def install_resources(manifests, *, existing_collection=True):
    """Install only the transitive resources used by these synthetic editions."""
    from . import library, programs

    ids = {p[k]["objectId"] for m in manifests for p in m["placements"].values()
           for k in ("resource", "knowledge")}
    docs = programs.materials()

    def refs(value):
        if isinstance(value, dict):
            if "objectId" in value:
                yield value["objectId"]
            for item in value.values():
                yield from refs(item)
        elif isinstance(value, list):
            for item in value:
                yield from refs(item)

    while True:
        expanded = ids | {key for doc in docs if doc["objectId"] in ids for key in refs(doc)}
        if expanded == ids:
            break
        ids = expanded
    with library.client(os.environ, "editor") as editor:
        # The fixture already owns the shared collection and its grants.
        class ExistingCollection:
            def call(self, operation, data, **kwargs):
                if operation in {"createCollection", "setGrant"}:
                    return {}
                return editor.call(operation, data, **kwargs)

        writer = ExistingCollection() if existing_collection else editor
        library.install(writer, manifests, [d for d in docs if d["objectId"] in ids])


def publish_isolated(instance):
    """Publish into a dedicated, initially empty acceptance instance only."""
    if not re.fullmatch(r"f6-change-pilot-[a-z0-9]{1,10}", instance):
        raise ValueError("Use a dedicated f6-change-pilot-<suffix> instance")
    from services.courses.http.auth import authorize
    from services.courses.learning import publication
    from services.courses.learning.library import Library
    from services.courses.storage import connect

    from . import library, programs
    from .bootstrap import bootstrap
    from .fixtures import lab_actors

    env = bootstrap(instance)
    with connect() as db:
        if db.execute("SELECT 1 FROM learning_courses LIMIT 1").fetchone():
            raise ValueError("Acceptance instance already contains published courses")
    library.provision(env)
    manifests = acceptance_manifests()
    install_resources(manifests, existing_collection=False)
    with library.client(os.environ, "courses", "learner") as reader:
        for m in manifests:
            prepared = publication.prepare(m, Library(reader, programs.supports),
                families=programs.families(), capabilities=m["requiredCapabilities"])
            if not prepared.ready:
                raise ValueError((m["edition"], prepared.gaps))
            with connect() as db:
                actor = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
                row = db.execute("""SELECT version FROM learning_courses
                    WHERE app_id=%s AND tenant_id=%s AND course=%s""",
                    (*actor.scope, m["course"])).fetchone()
                eid = publication.publish(db, actor, prepared, expected=row[0] if row else 0,
                    fingerprint=prepared.fingerprint, mastery_executor=True)
                print(m["edition"], eid)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True)
    publish_isolated(parser.parse_args().instance)
