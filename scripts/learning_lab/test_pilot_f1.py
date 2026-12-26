# ruff: noqa: F811
import json

import pytest

from scripts.learning_lab import pilot_f1, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_assessment,
    motion,
    pilot_access,
    session,
    tool_catalog,
    tool_sources,
    views,
)
from services.courses.learning.publication import edition as read_edition
from services.courses.learning.publication import prepare
from services.courses.storage import connect, digest
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


class Local:
    review = staticmethod(pilot_f1.supports)


def test_f1_pilot_is_separate_and_preserves_semantic_freshness():
    manifest = pilot_f1.edition()
    assert prepare(manifest, Local(), families=programs.families() | {pilot_f1.TEACH: "start-motion", pilot_f1.ASSESS: "F1"},
                   capabilities=manifest["requiredCapabilities"]).ready
    assert manifest["course"] != "physics-intro"
    assert manifest["steps"]["probe"]["variant"]["id"] == pilot_f1.ASSESS
    assert all(step["variant"]["id"] != pilot_f1.ASSESS for key, step in manifest["steps"].items()
               if key != "probe")
    assert programs.mastery_programs()["physics-intro"]["steps"]["probe"]["variant"]["id"] == "F2-ruler"
    identities = []
    for name in (pilot_f1.ASSESS, "F1-graph"):
        _, source = tool_sources.ASSESSMENT_REVIEWED[name]
        identities.append(tool_catalog.validate_source(
            {"id": "learning-demo:" + name, "revision": 1, "digest": digest(source)}, source
        )[1])
    assert identities[0] == identities[1]
    expected = motion.model(programs.variants()["F1-ruler"]["points"])
    assert motion.score("stop", "2 до 4 с", expected, 2)[0] == "complete"
    assert motion.score("distance", "10 м", expected, 2)[0] == "complete"
    assert motion.score("distance", "2 м", expected, 2)[0] == "incorrect"


def test_p1_previously_seen_graph_blocks_pilot_assessment(monkeypatch):
    monkeypatch.setattr(session, "seen", lambda *_: {"F1"})
    placement = pilot_f1.edition()["placements"]["probe-prompt"]
    assert not lesson_assessment.fresh_candidate(None, None, placement)


def test_f1_pilot_admission_is_owner_scoped(library_lab, monkeypatch):
    pilot_f1.install(__import__("os").environ)
    edition = pilot_f1.publish(__import__("os").environ)
    actors = lab_actors()
    with connect() as db:
        def principal(key):
            a = actors[key]
            return authorize(db, a["app_id"], a["tenant_id"], a["subject_id"], 1)

        learner, peer = principal("learner"), principal("peer")
        monkeypatch.delenv("COURSES_PILOT_F1_OWNER", raising=False)
        monkeypatch.delenv("COURSES_PILOT_F1_OWNERS", raising=False)
        with pytest.raises(Failure):
            session.enrollment(db, learner, edition, actors["teacher"]["subject_id"],
                               ["motion.v1", "ruler", "mastery.v1"])
        monkeypatch.setenv("COURSES_PILOT_F1_OWNER", json.dumps(learner.owner))
        choices = {c["id"]: c for c in views.catalog(db, learner, {}, programs.programs())["courses"]}
        assert edition in choices and not choices[edition]["canPrepare"]
        assert edition not in {c["id"] for c in views.catalog(db, peer, {})["courses"]}
        with pytest.raises(Failure):
            read_edition(db, peer, edition)
        with pytest.raises(Failure):
            session.enrollment(db, peer, edition, actors["teacher"]["subject_id"],
                               ["motion.v1", "ruler", "mastery.v1"])
        enrolled = session.enrollment(db, learner, edition, actors["teacher"]["subject_id"],
                                      ["motion.v1", "ruler", "mastery.v1"])
        assert enrolled["edition_id"] == edition
        monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", json.dumps([peer.owner]))
        outsider = principal("foreign")
        assert edition in {c["id"] for c in views.catalog(db, peer, {})["courses"]}
        assert edition not in {c["id"] for c in views.catalog(db, outsider, {})["courses"]}
        with pytest.raises(Failure):
            read_edition(db, outsider, edition)
        with pytest.raises(Failure):
            session.enrollment(db, outsider, edition, actors["teacher"]["subject_id"],
                               ["motion.v1", "ruler", "mastery.v1"])
        assert session.enrollment(db, peer, edition, actors["teacher"]["subject_id"],
                                  ["motion.v1", "ruler", "mastery.v1"])["edition_id"] == edition


def test_f1_pilot_additional_owner_is_exact_and_fail_closed(monkeypatch):
    class Actor:
        def __init__(self, owner):
            self.owner = owner

    old = Actor(("app", "tenant", "old"))
    new = Actor(("app", "tenant", "new"))
    outsider = Actor(("app", "other", "new"))
    monkeypatch.setenv("COURSES_PILOT_F1_OWNER", json.dumps(old.owner))
    monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", json.dumps([new.owner]))
    assert pilot_access.allowed(old, pilot_access.COURSE)
    assert pilot_access.allowed(new, pilot_access.COURSE)
    assert not pilot_access.allowed(outsider, pilot_access.COURSE)
    monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", "[]")
    assert pilot_access.allowed(old, pilot_access.COURSE)
    assert not pilot_access.allowed(new, pilot_access.COURSE)
    monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", '[["app","tenant"]]')
    assert not pilot_access.allowed(old, pilot_access.COURSE)
    assert not pilot_access.allowed(new, pilot_access.COURSE)
    assert pilot_access.allowed(outsider, "ordinary-course")


def test_f4_return_owner_cannot_access_other_pilots(monkeypatch):
    class Actor:
        def __init__(self, owner):
            self.owner = owner

    learner = Actor(("app", "tenant", "learner"))
    outsider = Actor(("app", "other", "learner"))
    monkeypatch.delenv("COURSES_PILOT_F1_OWNER", raising=False)
    monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", "[]")
    monkeypatch.setenv("COURSES_PILOT_F9_F4_OWNER", json.dumps(learner.owner))
    assert pilot_access.allowed(learner, "physics-f9-return-f4")
    assert not pilot_access.allowed(outsider, "physics-f9-return-f4")
    assert not pilot_access.allowed(learner, "physics-f9-return-f2")
    assert not pilot_access.allowed(learner, pilot_access.COURSE)
    assert not pilot_access.school_source_allowed(learner, "physics-f9-return-f4")
    monkeypatch.setenv("COURSES_PILOT_F9_F4_OWNER", '["app","tenant"]')
    assert not pilot_access.allowed(learner, "physics-f9-return-f4")
