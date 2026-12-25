"""AC-33–35, AC-45. Examples for the Preview handler.

Pass the validated Preview as the only caller input. Resolve templates, review
port and authorizations on the server. Use the lab catalog below only in tests.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import (
    authoring_inputs,
    families,
    import_options,
    programs,
    publication_inputs,
    supports,
)
from services.courses.contracts import Failure
from services.courses.learning import authoring, contracts
from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.profiles import Settings

NOW = datetime(2027, 1, 11, 8, tzinfo=UTC)
PROOF = authoring.Evidence(
    Ref("mobile-appsec"), Ref("retention"), "work", "decision", NOW
)


class Catalog:
    review = staticmethod(supports)


@pytest.fixture
def opts():
    return {
        "templates": programs(),
        "families": families(),
        "capabilities": {"motion.v1", "ruler", "graph", "appsec.v1", "text"},
        "now": NOW,
    }


def reviewed():
    # A separately recorded editorial decision pins these specific test inputs.
    briefs = seed()["tasks"]
    return {"briefs": briefs, "approval": authoring.review_key(briefs)}


def test_personal_mobile_example(opts):
    request = contracts.Preview.model_validate(authoring_inputs()["request"])
    original = deepcopy(opts["templates"])
    base = authoring.prepare(request, Catalog(), **opts, **reviewed())
    draft = authoring.prepare(
        request, Catalog(), **opts, **reviewed(), evidence=[PROOF]
    )
    assert base.ready and draft.ready
    assert base.minutes == draft.minutes + 4
    assert draft.manifest["entry"] == "proposal" and "diagnostic" not in draft.plan
    assert draft.remaining == ("visibility", "authorship", "justification")
    assert draft.manifest["criteria"] == original["mobile-appsec"]["criteria"]
    assert original == opts["templates"]
    report = contracts.DraftReport.model_validate(draft.report(1))
    summary = " ".join(report.summary)
    for key in (
        "60 мин",
        "77 мин",
        "transfer",
        "Редактор подтвердил",
        "retention",
        "сокращена",
        "грейд не указан",
    ):
        assert key in summary
    a, b = draft.candidates
    assert a["role"] == "AppSec" and a["specialization"] == "Mobile"
    assert a["independent"] and a["grade"] is None and a["translations"] == ["brief-en"]
    assert a["source"] == Ref("brief").wire()
    assert a["skills"] == ["retention", "visibility"]
    assert b["grade"] == "Middle" and b["skills"] == ["authorship"]


def test_school_sources_example(opts):
    inputs = authoring_inputs()
    template = authoring.prepare(inputs["template"], Catalog(), **opts)
    assert (
        template.ready
        and template.manifest["origin"]["source"]["id"]
        == inputs["template"]["origin"]["editionId"]
    )
    school = inputs["import"]
    before = import_options(corrected=False)
    before["external"]["sections"][1]["text"] = "NEVER-COPY"
    before["external"]["completed"] = True
    blocked = authoring.prepare(school, Catalog(), **opts, **before)
    assert not blocked.ready and "Проверка" in blocked.gaps[0]
    observe, graph, check = blocked.sections
    assert observe["copy"] == before["external"]["sections"][0]["text"]
    assert graph["matches"] == ["read"] and graph["link"] == before["external"]["url"]
    assert not check["rights"] and "NEVER-COPY" not in repr(blocked)
    assert all(
        row["author"] == before["external"]["author"] for row in blocked.sections
    )
    assert len(blocked.remaining) == 6
    fixed = authoring.prepare(school, Catalog(), **opts, **import_options())
    assert fixed.ready and fixed.fingerprint != blocked.fingerprint
    assert fixed.sections[-1]["replacement"] == "transfer-prompt"
    assert fixed.manifest == publication_inputs()[-1]
    assert observe["placement"] in fixed.plan["watch"]["placements"]
    assert fixed.remaining == blocked.remaining
    contracts.DraftReport.model_validate(fixed.report(1))


def test_three_origins_same_goal(opts):
    m = opts["templates"]["physics-9"]
    req = authoring_inputs()["request"]["origin"]
    req.update(goal="Объяснить график движения", platform="web")
    inputs = [
        {"kind": "template", "editionId": m["edition"]},
        authoring_inputs()["import"]["origin"],
        req,
    ]
    drafts = [
        authoring.prepare(
            {"course": "physics-9", "origin": i}, Catalog(), **opts, **import_options()
        )
        for i in inputs
    ]
    assert all(
        d.ready and d.manifest["goals"] == m["goals"] and not d.candidates
        for d in drafts
    )
    assert len({d.fingerprint for d in drafts}) == 3
    assert "watch-external-observe" not in m["placements"]


def test_import_does_not_inherit_other_rights(opts):
    req = authoring_inputs()["import"]
    args = import_options()
    args["external"]["rights"] = ["link"]
    draft = authoring.prepare(req, Catalog(), **args, **opts)
    assert not draft.ready and not draft.sections
    args = import_options()
    args["external"]["sections"][0]["text"] = "modified"
    args["replacements"]["check"] = "watch-prompt"
    draft = authoring.prepare(req, Catalog(), **args, **opts)
    assert not draft.ready and "copy" not in draft.sections[0]
    assert "replacement" not in draft.sections[-1]
    args["external"]["sections"][0]["rights"] = ["link"]
    draft = authoring.prepare(req, Catalog(), **args, **opts)
    assert (
        not draft.ready and "watch-external-observe" not in draft.manifest["placements"]
    )


def test_editor_review_and_permissions(opts):
    req = authoring_inputs()["request"]
    args = reviewed()
    assert not authoring.prepare(req, Catalog(), **opts, briefs=args["briefs"]).ready
    args["briefs"][1]["text"] += "!"
    assert not authoring.prepare(req, Catalog(), **opts, **args).ready
    args["briefs"][0]["permitted"] = False
    args["approval"] = authoring.review_key(args["briefs"])
    draft = authoring.prepare(req, Catalog(), **opts, **args)
    assert not draft.ready and len(draft.candidates) == 1
    assert "brief-ru" not in repr(draft.candidates)


@pytest.mark.parametrize(
    "change",
    [
        {"target": Ref("physics-9")},
        {"criterion": Ref("retention", 2)},
        {"current": False},
        {"independent": False},
        {"observed": NOW - timedelta(days=90)},
        {"observed": NOW + timedelta(seconds=1)},
        {"work": ""},
        {"decision": ""},
    ],
)
def test_proof_binding(change, opts):
    draft = authoring.prepare(
        authoring_inputs()["request"],
        Catalog(),
        **opts,
        **reviewed(),
        evidence=[replace(PROOF, **change)],
    )
    assert draft.ready and "diagnostic" in draft.plan and "retention" in draft.remaining


def test_joint_proof_same_work(opts):
    a = replace(PROOF, criterion=Ref("authorship"))
    j = replace(PROOF, criterion=Ref("justification", 2))

    def needs(proof):
        return authoring.prepare(
            authoring_inputs()["request"],
            Catalog(),
            **opts,
            **reviewed(),
            evidence=[a, proof],
        ).remaining

    assert needs(j) == ("retention", "visibility")
    assert needs(replace(j, work="another")) == (
        "retention",
        "visibility",
        "authorship",
        "justification",
    )


def test_format_trial_and_captions(opts):
    class Formats:
        def review(self, m):
            items = supports(m)
            items["film"] = items["example-visibility-en"]
            return items

    m = opts["templates"]["mobile-appsec"]
    text = "example-visibility-en"
    m["placements"]["film"] = deepcopy(m["placements"][text])
    m["placements"]["film"]["format"] = "video"
    m["placements"]["film"]["resource"]["objectId"] = "optional-film"
    m["steps"]["example"]["placements"].append("film")
    req = authoring_inputs()["request"]

    def draft(**kw):
        return authoring.prepare(req, Formats(), **opts, **reviewed(), **kw)

    first = draft()
    assert (
        first.ready
        and first.optional == ("film",)
        and text in first.plan["example"]["placements"]
    )
    second = draft(captions={"film": ["ru"]})
    assert second.ready and "film" in second.plan["example"]["placements"]
    assert first.remaining == second.remaining
    req["origin"]["listening"] = []
    assert any("пробу формата video" in n for n in draft().notes)
    clarified = draft(settings=Settings(trials={"video": {"en": "difficult"}}))
    assert clarified.ready and "film" in clarified.optional


def test_window_budget_includes_overlaps_and_deadline(opts):
    req = authoring_inputs()["request"]
    req["origin"]["windows"] = [
        {"start": start, "minutes": 20}
        for start in (
            "2027-01-12T19:30:00+03:00",
            "2027-01-12T16:44:00Z",
            "2027-01-13T00:00:00Z",
        )
    ]
    result = authoring.prepare(req, Catalog(), **opts, **reviewed())
    assert any("доступно 30 мин" in n for n in result.notes)


@pytest.mark.parametrize(
    "kind,patch,status",
    [
        ("template", {"editionId": "older"}, 409),
        ("import", {"revision": 2}, 404),
        ("request", {"deadline": "2027-01-01"}, 422),
        ("request", {"approval": "yes"}, 422),
        ("request", {"evidence": []}, 422),
    ],
)
def test_reject_stale_and_untrusted_inputs(kind, patch, status, opts):
    req = authoring_inputs()[kind]
    req["origin"].update(patch)
    with pytest.raises(Failure) as exc:
        authoring.prepare(req, Catalog(), **opts, **import_options())
    assert exc.value.status == status


@pytest.mark.parametrize("course", ["physics-intro", "physics-9", "mobile-appsec"])
def test_cycle_before_release(course, opts):
    m = opts["templates"][course]
    req = {"course": course, "origin": {"kind": "template", "editionId": m["edition"]}}
    goal = next(
        k for k, g in m["goals"].items() if g["prerequisites"] and g["recommended"]
    )
    first = m["goals"][goal]["prerequisites"][0]
    deps = m["goals"][first]["prerequisites"]
    deps.append(goal)
    bad = authoring.prepare(req, Catalog(), **opts)
    assert not bad.ready and "Цикл" in bad.gaps[0] and goal in bad.gaps[0]
    deps.clear()
    assert authoring.prepare(req, Catalog(), **opts).ready


def test_recommendation_is_shortenable_but_required_work_remains(opts):
    request = authoring_inputs()["request"]
    draft = authoring.prepare(
        request,
        Catalog(),
        **opts,
        **reviewed(),
        evidence=[replace(PROOF, criterion=Ref("visibility"))],
    )
    assert draft.ready and draft.manifest["entry"] == "diagnostic"
    order = next(n for n in draft.notes if n.startswith("Порядок работы"))
    goals = draft.manifest["goals"]
    assert goals["privacy"]["title"] not in order
    assert order.index(goals["retain"]["title"]) < order.index(
        goals["dispatch"]["title"]
    )
    assert any("обязательно" in n for n in draft.notes)
    assert any("рекомендуется" in n for n in draft.notes)


def test_disallowed_or_seen_assessment_is_not_a_replacement(opts):
    source = authoring_inputs()["import"]

    class NoAssessment:
        def review(self, m):
            rows = supports(m)
            del rows["transfer-prompt"]
            return rows

    assert not authoring.prepare(
        source, NoAssessment(), **opts, **import_options()
    ).ready
    assert not authoring.prepare(
        source, Catalog(), **opts, **import_options(), seen={families()["F2-graph"]}
    ).ready
