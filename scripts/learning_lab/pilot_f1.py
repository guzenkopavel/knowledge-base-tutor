"""Explicit, isolated F1 assessment edition for the local pilot learner."""

from copy import deepcopy

from . import programs

COURSE = "physics-f6-f1-assessment"
TEACH = "pilot-f1-teach"
ASSESS = "pilot-f1-assess"


def edition():
    m = deepcopy(programs.mastery_programs()["physics-intro"])
    m.update(course=COURSE, edition=COURSE + "-1", title="Физика · самостоятельная проба F1")
    # Teach with the separate start-ruler example. F1 is first exposed by
    # the independent placement; remove the video of F1 from the teaching path.
    for step in m["steps"].values():
        step["module"] = COURSE
        if step["variant"]["id"] == "F1-ruler":
            step["variant"] = programs.Ref(TEACH).wire()
            m["placements"][step["placements"][0]]["resource"] = programs.ref(TEACH)
        if "watch-V1" in step["placements"]:
            step["placements"].remove("watch-V1")
            del m["placements"]["watch-V1"]
    m["steps"]["probe"]["variant"] = programs.Ref(ASSESS).wire()
    m["placements"]["probe-prompt"]["resource"] = programs.ref(ASSESS)
    return m


def supports(manifest):
    from services.courses.learning.methods import Support

    approved = programs.supports(manifest)
    for ident, p in manifest["placements"].items():
        key = p["resource"]["objectId"]
        if p["resource"] == programs.ref(key) and key in {TEACH, ASSESS} and p["format"] == "quiz":
            approved[ident] = Support(frozenset({"practice", "assess"}), views=frozenset({"ruler"}))
    return approved


def publish(env):
    from services.courses.http.auth import authorize
    from services.courses.learning.library import Library
    from services.courses.learning.publication import prepare
    from services.courses.learning.publication import publish as release
    from services.courses.storage import connect

    from .fixtures import lab_actors
    from .library import client

    m = edition()
    with client(env, "courses", "learner") as reader:
        preview = prepare(m, Library(reader, supports), families=programs.families() | {TEACH: "start-motion", ASSESS: "F1"},
                          capabilities=m["requiredCapabilities"])
    if not preview.ready:
        raise ValueError(preview.gaps)
    who = lab_actors()["author"]
    with connect() as db:
        actor = authorize(db, who["app_id"], who["tenant_id"], who["subject_id"], 1)
        previous = db.execute("""SELECT edition_id FROM learning_courses
            WHERE app_id=%s AND tenant_id=%s AND course=%s""", (*actor.scope, COURSE)).fetchone()
        if previous:
            existing = db.execute("SELECT manifest FROM learning_editions WHERE id=%s", previous).fetchone()
            if not existing or existing[0] != m:
                raise ValueError("Unexpected existing pilot edition")
            return previous[0]
        return release(db, actor, preview, expected=0, fingerprint=preview.fingerprint,
                       mastery_executor=True)


def install(env):
    """Publish separate immutable pilot resources with their own reviewed links."""
    from services.courses.storage import digest

    from .library import client

    m = edition()
    reason = "Проверено на синтетических данных редакции 1"
    with client(env, "editor", "learner") as editor:
        docs = {d["objectId"]: d for d in programs.materials()}
        for original, ident, title in (("start-ruler", TEACH, "Пример движения F1 · вводная проба"),
                                       ("F1-ruler", ASSESS, "Самостоятельная проба F1")):
            rights = ["discover", "store", "display", "review"] + (
                ["teach"] if ident == TEACH else ["assess", "evaluate"]
            )
            doc = {**docs[original], "objectId": ident, "title": title, "rights": rights}
            editor.call("importRevision", doc, key=digest(["importRevision", doc]))

        def review(data):
            return editor.call("review", data, key=digest(["review", data]))

        for p in m["placements"].values():
            ref, target = p["resource"], p["knowledge"]
            if ref["objectId"] not in {TEACH, ASSESS} or p["format"] != "quiz":
                continue
            purpose = p["purpose"]
            for pointer in (ref, target):
                review({"action": "approve", "ref": pointer, "purpose": purpose, "reason": reason})
            link = {"from": ref, "to": target, "scope": "В пределах учебного примера",
                    "role": p["role"], "basis": reason, "provenance": ref,
                    "observedAction": docs["start-ruler" if ref["objectId"] == TEACH else "F1-ruler"]["observedAction"]}
            proposal = review({"action": "propose", "link": link, "purpose": purpose, "reason": reason})
            review({"action": "approve", "ref": ref, "linkId": proposal["linkId"],
                    "purpose": purpose, "reason": reason})
