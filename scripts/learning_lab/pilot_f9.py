"""Scoped, immutable returning F9 editions for the local pilot.

Publication is explicit. These editions do not replace the public F9 course.
"""

from copy import deepcopy

from services.courses.learning.methods import Support
from services.courses.learning.tool_sources import ASSESSMENT_REVIEWED

from . import dt4_programs, programs

COURSES = {"F2": "physics-f9-return-f2", "F4": "physics-f9-return-f4"}


def edition(transfer="F2"):
    if transfer not in COURSES:
        raise ValueError("unknown returning edition")
    seen = {"F1"} | ({"F2"} if transfer == "F4" else set())
    manifest = deepcopy(programs.mastery_programs(seen=seen)["physics-9"])
    manifest.update(course=COURSES[transfer], edition=COURSES[transfer] + "-1-dt4",
                    title="Физика для 9-го класса · продолжение " + transfer)
    # The earlier F1 ruler does not prove graph reading. Both editions retain
    # a fresh graph assessment for read and one six-criterion transfer task.
    step = manifest["steps"]["diagnostic"]
    step["variant"] = programs.Ref("F5-graph").wire()
    step["criteria"] = ["stop"]
    manifest["placements"]["diagnostic-prompt"]["resource"] = programs.ref("F5-graph")
    manifest["steps"]["transfer"]["variant"] = programs.Ref(transfer + "-graph").wire()
    manifest["placements"]["transfer-prompt"]["resource"] = programs.ref(transfer + "-graph")
    return manifest


def supports(manifest):
    approved = dt4_programs.supports(manifest)
    for pid, p in manifest["placements"].items():
        ident = p["resource"]["objectId"]
        if ident == "F5-graph" and p["resource"] == programs.ref(ident):
            approved[pid] = Support(frozenset({"assess"}), views=frozenset({"graph"}))
    return approved


def families():
    return dt4_programs.families() | {"F5-graph": "F5"}


def documents():
    import json

    result = []
    for ident, question in (("F5-graph", "Укажи все интервалы покоя с единицами времени."),):
        data = ASSESSMENT_REVIEWED[ident][1]
        text = dt4_programs.source_text(data) + " " + question
        result.append(programs._base(ident, "Условие · " + ident, "resource") | {
            "format": "quiz", "asset": programs._asset(text), "fragments": [],
            "dependencies": [], "observedAction": text,
            "evaluation": {"key": json.dumps({"t": data["t"], "x": data["x"]})},
        })
    return result


def install(env):
    """Explicitly register immutable synthetic quiz resources and their links."""
    from services.courses.storage import digest

    from .library import client

    manifests = [edition("F2"), edition("F4")]
    docs = [*programs.materials(), *documents()]
    assets = {d["objectId"]: d for d in docs}
    needed = {p[k]["objectId"] for m in manifests for p in m["placements"].values()
              for k in ("resource", "knowledge")}
    pending = list(needed)
    while pending:
        for ref in assets[pending.pop()].get("dependencies", []):
            if ref["objectId"] not in needed:
                needed.add(ref["objectId"])
                pending.append(ref["objectId"])
    with client(env, "editor", "learner") as editor:
        def write(op, data):
            return editor.call(op, data, key=digest([op, data]))

        for doc in docs:
            if doc["objectId"] in needed:
                write("importRevision", doc)
        seen = set()
        reason = "Проверено на синтетических данных редакции 1"
        for manifest in manifests:
            for p in manifest["placements"].values():
                ref, target, purpose = p["resource"], p["knowledge"], p["purpose"]
                for pointer in (target, ref):
                    marker = digest([pointer, purpose])
                    if marker not in seen:
                        write("review", {"action": "approve", "ref": pointer,
                                         "purpose": purpose, "reason": reason})
                        seen.add(marker)
                link = {"from": ref, "to": target, "scope": "В пределах учебного примера",
                        "role": p["role"], "basis": reason, "provenance": ref}
                if p["role"] in {"practice", "assess"}:
                    link["observedAction"] = assets[ref["objectId"]]["observedAction"]
                marker = digest([link, purpose])
                if marker in seen:
                    continue
                seen.add(marker)
                proposal = write("review", {"action": "propose", "link": link,
                                            "purpose": purpose, "reason": reason})
                write("review", {"action": "approve", "ref": ref, "linkId": proposal["linkId"],
                                 "purpose": purpose, "reason": reason})


def publish(env, transfer="F2"):
    """Publish only the named pilot edition using actual Library permissions."""
    from services.courses.http.auth import authorize
    from services.courses.learning.library import Library
    from services.courses.learning.publication import prepare
    from services.courses.learning.publication import publish as release
    from services.courses.storage import connect

    from .fixtures import lab_actors
    from .library import client

    m = edition(transfer)
    with client(env, "courses", "learner") as reader:
        plan = prepare(m, Library(reader, supports), families=families(),
                       capabilities=m["requiredCapabilities"])
    if not plan.ready:
        raise ValueError(plan.gaps)
    author = lab_actors()["author"]
    with connect() as db:
        actor = authorize(db, author["app_id"], author["tenant_id"], author["subject_id"], 1)
        prior = db.execute("""SELECT edition_id FROM learning_courses
            WHERE app_id=%s AND tenant_id=%s AND course=%s""", (*actor.scope, m["course"])).fetchone()
        if prior:
            saved = db.execute("SELECT manifest FROM learning_editions WHERE id=%s", prior).fetchone()
            if not saved or saved[0] != m:
                raise ValueError("unexpected existing pilot edition")
            return prior[0]
        return release(db, actor, plan, expected=0, fingerprint=plan.fingerprint, mastery_executor=True)
