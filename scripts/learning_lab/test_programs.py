"""Test local publication inputs through Courses and Library contracts, offline."""

import json
from copy import deepcopy

import pytest

from scripts.learning_lab.fixtures.oracles import CASE_ANSWERS, motion_reference
from scripts.learning_lab.programs import (
    COLLECTION,
    authoring_inputs,
    cases,
    families,
    mastery_programs,
    materials,
    programs,
    supports,
    variants,
)
from services.courses.learning import appsec, motion, publication
from services.courses.learning.contracts import Preview
from services.courses.learning.curriculum import compare_profiles, validate_bindings
from services.courses.learning.methods import compile_methods, transition
from services.courses.learning.port import Command
from services.courses.storage import digest
from services.knowledge_library import fragments, wire


class Local:
    review = staticmethod(supports)


def test_legacy_library_revisions_unchanged():
    legacy = [d for d in materials() if not d["objectId"].startswith(("study-", "dt3-"))]
    assert digest(legacy) == "124cdd62c84f2ae18dc3f176d8abf201a9d4550c6d5de19f1a760c51882d21fa"


@pytest.mark.parametrize("seen", [set(), {"F1", "F2"}])
def test_mastery_editions_have_licensed_teaching_for_each_goal(seen):
    docs = {d["objectId"]: d for d in materials()}
    for manifest in mastery_programs(seen=seen).values():
        assert prepare(manifest, seen).ready
        for goal in manifest["goals"]:
            candidates = [p for p in manifest["placements"].values()
                          if p["goal"] == goal and p["purpose"] == "teach"
                          and p["format"] == "text" and not p["assists"]
                          and p["resource"]["objectId"].startswith("study-")]
            assert len(candidates) == 1
            doc = docs[candidates[0]["resource"]["objectId"]]
            assert {"model", "teach", "review"} <= set(doc["rights"])
            assert all("model" in docs[d["objectId"]]["rights"] for d in doc["dependencies"])
        for step in manifest["steps"].values():
            if step["method"]["id"] == "M6":
                assert all(manifest["placements"][p]["purpose"] == "assess" for p in step["placements"])


def test_known_intro_probe_is_replaced_only_in_new_edition():
    assert not prepare(programs()["physics-intro"], seen={"F2"}).ready
    updated = mastery_programs(seen={"F2"})["physics-intro"]
    assert updated["steps"]["probe"]["variant"]["id"] == "F4-ruler"
    assert prepare(updated, seen={"F2"}).ready


def prepare(manifest, seen=()):
    return publication.prepare(
        manifest,
        Local(),
        families=families(),
        capabilities=manifest["requiredCapabilities"],
        seen=seen,
    )


def test_import_contract_dependency_order_and_visibility():
    docs = {}
    for doc in materials():
        wire.validator("Import").validate(doc)
        fragments.validate(doc)
        assert doc["collectionId"] == COLLECTION and doc["objectId"] not in docs
        assert all(r["objectId"] in docs for r in doc.get("dependencies", []))
        if doc["kind"] == "knowledge":
            assertion = doc["knowledge"]
            assert docs[assertion["concept"]["objectId"]]["kind"] == "concept"
            for proof in assertion["evidence"]:
                source = docs[proof["source"]["objectId"]]
                assert (
                    source["kind"] == "source"
                    and proof["basis"] in source["asset"]["text"]
                )
        if doc.get("format") == "quiz":
            assert doc["observedAction"]
            assert "evaluation" in doc
            assert doc["asset"]["text"] == variants()[doc["objectId"]]["text"]
        docs[doc["objectId"]] = doc
    assert docs["V1"]["fragments"][0]["locator"] == {
        "unit": "ms",
        "start": 12000,
        "end": 18000,
    }
    assert json.loads(docs["V1"]["asset"]["text"])["points"][1:3] == [
        [12000, 2, 6],
        [18000, 4, 6],
    ]
    for manifest in programs().values():
        for placement in manifest["placements"].values():
            resource = docs[placement["resource"]["objectId"]]
            assert placement["purpose"] in resource["rights"]
            assert placement["format"] == resource["format"]
            assert placement["language"] == resource["language"]
            fragments.select(resource, placement["resource"], placement["purpose"])
            assert docs[placement["knowledge"]["objectId"]]["kind"] == "knowledge"
    for item in variants().values():
        assert set(item) <= {"id", "language", "view", "text", "points"}
        assert not any(s in item["text"] for s in ("10 м", "превью", "1,67"))
    assert "evaluation" not in json.dumps(programs())


@pytest.mark.parametrize("course", ["physics-intro", "physics-9", "mobile-appsec"])
def test_compilation_and_prerequisite_cycle(course):
    manifest = programs()[course]
    publication.SCHEMA.validate(manifest)
    validate_bindings(manifest)
    compiled = compile_methods(
        manifest, resources=supports(manifest), families=families()
    )
    assert set(compiled) == manifest["steps"].keys()
    assert prepare(manifest).ready
    assert all(s.placements[0] == key + "-prompt" for key, s in compiled.items())
    assert all(
        step["variant"]["id"] in variants() for step in manifest["steps"].values()
    )
    for step in manifest["steps"].values():
        task = manifest["placements"][step["placements"][0]]
        assert step["variant"]["id"] == task["resource"]["objectId"]
        if step["mode"] != "training":
            assert task["role"] == task["purpose"] == "assess" and not task["assists"]
    bad = deepcopy(manifest)
    [target] = [
        k for k, g in bad["goals"].items() if g["prerequisites"] and g["recommended"]
    ]
    prerequisite = bad["goals"][target]["prerequisites"][0]
    bad["goals"][prerequisite]["prerequisites"].append(target)
    assert "Цикл" in prepare(bad).gaps[0]
    assert prepare(manifest).ready


def route(manifest, choices):
    """Walk the compiled transition table; assert no repeated independent family."""
    key = manifest["entry"]
    steps = manifest["steps"]
    remaining = steps[key]["maxRepeats"]
    visited = []
    seen = set()
    while not key.startswith("@"):
        step = steps[key]
        visited.append(key)
        family = families()[step["variant"]["id"]]
        if step["mode"] != "training":
            assert family not in seen
        seen.add(family)
        assert len(visited) <= 2 * len(steps)
        key, remaining = transition(
            manifest, key, choices.get(key, "success"), remaining
        )
    return [*visited, key]


def test_intro_branches_and_recovery_point():
    intro = programs()["physics-intro"]
    assert route(intro, {}) == ["diagnostic", "watch", "explain", "probe", "@finish"]
    assert route(intro, {"watch": "difficulty"}) == [
        "diagnostic",
        "watch",
        "example",
        "practice",
        "probe",
        "@finish",
    ]
    assert route(intro, {"watch": "decline", "practice": "difficulty"})[-3:] == [
        "practice",
        "practice",
        "@pause",
    ]
    assert intro["profile"]["revision"] == 2
    rows = compare_profiles("physics-intro", "physics-9", source_revision=2)["rows"]
    assert [r["criterion"]["id"] for r in rows if r["candidates"]] == ["distance"]


def test_graph_reuse_and_unseen_transfer():
    fresh = programs()["physics-9"]
    assert fresh["steps"]["diagnostic"]["variant"]["id"] == "F1-graph"
    assert not prepare(fresh, seen={"F1"}).ready
    editions = {fresh["edition"]}
    for known, variant in (
        ({"F1", "start-motion"}, "F2-graph"),
        ({"F1", "F2", "start-motion"}, "F4-graph"),
    ):
        ninth = programs(seen=known)["physics-9"]
        assert prepare(ninth, known).ready
        assert ninth["steps"]["transfer"]["variant"]["id"] == variant
        assert ninth["steps"]["probe"]["variant"]["id"] == "F3-graph"
        assert (
            ninth["placements"]["watch-V1"]["resource"]
            == programs()["physics-intro"]["placements"]["watch-V1"]["resource"]
        )
        assert route(ninth, {"compare": "decline"}) == [
            "diagnostic",
            "watch",
            "compare",
            "example",
            "probe",
            "transfer",
            "@finish",
        ]
        editions.add(ninth["edition"])
    assert len(editions) == 3


def test_individual_request_and_appsec_branches():
    inputs = authoring_inputs()
    for kind, request in inputs.items():
        assert Preview.model_validate(request).origin.kind == kind
    course = programs()["mobile-appsec"]
    assert route(course, {}) == [
        "diagnostic",
        "proposal",
        "defense",
        "homework",
        "transfer",
        "@finish",
    ]
    assert route(course, {"proposal": "difficulty"})[2:5] == [
        "example",
        "practice",
        "defense",
    ]
    assert set(cases()) >= {"start-tablet", "homework", "A-17", "report"}
    assert course["steps"]["homework"]["minutes"] == 40
    assert course["steps"]["transfer"]["placements"] == ["transfer-prompt"]
    assert course["placements"]["example-visibility-en"]["language"] == "en"
    assert not course["placements"]["example-visibility-en"]["mandatory"]


def test_each_quiz_has_executable_private_basis():
    documents = {doc["objectId"]: doc for doc in materials()}

    def app_answer(name):
        if name == "start-tablet":
            return {"retention": "Ирина снова открывает сохранённый документ."}
        if name == "homework":
            return {
                "retention": "Нина снова открывает сохранённый документ.",
                "visibility": "Олег не видит текст, заголовок и превью.",
                "authorship": "После входа Нины проверить права и отправить от её имени.",
            }
        answer = CASE_ANSWERS[name]
        return {
            **{k: answer[k] for k in ("retention", "visibility")},
            "authorship": answer["authorship"][0],
        }

    for manifest in [*programs().values(), programs(seen={"F1", "F2"})["physics-9"]]:
        for name, step in manifest["steps"].items():
            variant = step["variant"]["id"]
            rubric = json.loads(documents[variant]["evaluation"]["key"])
            if step["type"] == "motion.v1":
                score = motion.evaluate
                reference = motion_reference(variants()[variant]["points"])
                work = {
                    "stop": ";".join(f"{a}-{b} с" for a, b in reference["stops"])
                    or "нет",
                    "velocity": ";".join(f"{v} м/с" for v in reference["velocities"]),
                    "distance": f"{reference['distance']} м",
                    "displacement": f"{reference['displacement']} м",
                    "mean-speed": f"{reference['mean_speed']} м/с",
                    "justification": "Δx / Δt",
                }
            else:
                score = appsec.evaluate
                work = app_answer(variant)
            cmd = Command.model_validate(
                {
                    "scope": {
                        "app": "a",
                        "tenant": "sample",
                        "subject": "learner",
                        "enrollmentId": "practice",
                    },
                    "generation": 1,
                    "stateVersion": 1,
                    "editionId": manifest["edition"],
                    "operationId": "evaluate",
                    "schemaVersion": "2",
                    "subjectType": step["type"],
                    "submissionId": "check",
                    "attempt": {
                        "attemptId": "sample",
                        "stepId": name,
                        "variantId": variant,
                        "variantRevision": 1,
                        "mode": step["mode"],
                        "workRevision": 1,
                        "criteria": [
                            {
                                "criterionId": key,
                                "revision": manifest["criteria"][key]["criterion"][
                                    "revision"
                                ],
                                "assistance": [],
                            }
                            for key in step["criteria"]
                        ],
                    },
                    "work": work,
                    "attachmentIds": [],
                    "evaluationRef": variant,
                }
            )
            result = score(cmd, rubric)
            result.verify(cmd)
            assert result.state == "confirmed" and all(
                o.level == "complete" for o in result.observations
            ), variant
