"""Fixed F9 and A-17 reject consent to a valid changed outcome in an isolated lab."""
import os
from copy import deepcopy

from fastapi.testclient import TestClient

from scripts.learning_lab import dt3_programs, library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.http.auth import authorize
from services.courses.learning import publication
from services.courses.learning.library import Library
from services.courses.storage import connect, uid

from .test_mastery_authoring import library_lab  # noqa: F401


def test_fixed_f9_and_appsec_reject_changed_requirements(library_lab):  # noqa: F811
    bases = programs.mastery_programs()
    candidates = [dt3_programs.flexible_motion(graph=True), dt3_programs.flexible_appsec(notification=True)]
    courses = ["physics-9", "mobile-appsec"]
    pairs = []
    for course, candidate in zip(courses, candidates, strict=True):
        candidate["course"] = course
        candidate["edition"] += "-fixed-policy-test"
        candidate["outcomePolicy"] = "fixed"
        pairs.append((deepcopy(bases[course]), candidate))
    manifests = [m for pair in pairs for m in pair]
    ids = {p[k]["objectId"] for m in manifests for p in m["placements"].values()
           for k in ("resource", "knowledge")}
    all_docs = programs.materials()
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
        expanded = ids | {key for d in all_docs if d["objectId"] in ids for key in refs(d)}
        if expanded == ids:
            break
        ids = expanded
    docs = [d for d in all_docs if d["objectId"] in ids]
    # The shared fixture already created the collection and its grants.
    # Reuse those grants while installing the additional synthetic revisions.
    with library.client(os.environ, "editor") as editor:
        class ExistingCollection:
            def call(self, operation, data, **kwargs):
                if operation in {"createCollection", "setGrant"}:
                    return {}
                return editor.call(operation, data, **kwargs)

        library.install(ExistingCollection(), manifests, docs)

    editions = []
    with library.client(os.environ, "courses", "learner") as reader:
        for base, candidate in pairs:
            pair = []
            for expected, manifest in enumerate((base, candidate)):
                prepared = publication.prepare(manifest, Library(reader, programs.supports),
                    families=programs.families(), capabilities=manifest["requiredCapabilities"])
                assert prepared.ready, prepared.gaps
                with connect() as db:
                    actor = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
                    pair.append(publication.publish(db, actor, prepared, expected=expected,
                                                    fingerprint=prepared.fingerprint))
            editions.append(pair)
    os.environ["COURSES_DEEPTUTOR_EDITIONS"] = ",".join(x for pair in editions for x in pair)
    app = application()
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]

    def post(path, body, version=0):
        return client.post("/v2/courses" + path, json=body,
            headers={"if-match": f'"{version}"', "idempotency-key": uid()})

    def get(path):
        return client.get("/v2/courses" + path)

    for (base_id, candidate_id), (base, _candidate) in zip(editions, pairs, strict=True):
        enrolled = post("/enrollments", {"editionId": base_id,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*base["requiredCapabilities"], "mastery.v1"]})
        assert enrolled.status_code == 200, enrolled.text
        eid = enrolled.json()["resourceId"]
        changes = get(f"/enrollments/{eid}/changes").json()
        candidate = next(c for c in changes["candidates"] if c["id"] == candidate_id)
        proposed = post(f"/enrollments/{eid}/changes", {"targetEditionId": candidate_id,
            "reason": "Проверить альтернативные обязательные результаты",
            "removeGoals": [g["id"] for g in candidate["removedGoals"]]}, 1)
        assert proposed.status_code == 200, proposed.text
        cid = proposed.json()["resourceId"]
        view = next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == cid)
        assert view["policy"] == "fixed" and view["outcomesChanged"]
        assert view["before"] != view["after"]
        denied = post(f"/enrollments/{eid}/changes/{cid}/decision",
                      {"decision": "accept", "digest": view["digest"]}, view["version"])
        assert denied.status_code == 403 and denied.json()["code"] == "action_denied", denied.text
        assert next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == cid)["status"] == "proposed"
