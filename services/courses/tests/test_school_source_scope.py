"""School suggestions cannot silently select a separate pilot course."""

import json

import pytest

from services.courses.contracts import Failure
from services.courses.learning import curriculum, intents, publication
from services.courses.storage.ports import Actor


def test_school_source_keeps_canonical_course_and_pilot_access(monkeypatch):
    actor = Actor("a", "tenant", "learner", frozenset({"learn"}), 1)
    option = curriculum.school_options("RU", "9", "Физика")["options"][0]
    base = {"course": "public-physics-course", "profile": option["profile"], "curriculum": option["curriculum"]}
    rows = [("restricted", {**base, "course": "physics-f9-return-f4"}),
            ("other", {**base, "course": "physics-f9-return-f2"}), ("base", base)]

    class Editions:
        def execute(self, *_args):
            return self

        def fetchall(self):
            return rows

    monkeypatch.setattr(intents.mastery, "selected", lambda *_: True)
    monkeypatch.delenv("COURSES_PILOT_F1_OWNER", raising=False)
    monkeypatch.delenv("COURSES_PILOT_F1_OWNERS", raising=False)
    assert intents.school_options(Editions(), actor, "RU", "9", "Физика")["options"][0]["sourceEditionId"] == "base"

    monkeypatch.setenv("COURSES_PILOT_F1_OWNERS", json.dumps([list(actor.owner)]))
    assert intents.school_options(Editions(), actor, "RU", "9", "Физика")["options"][0]["sourceEditionId"] == "base"
    rows.pop()
    assert intents.school_options(Editions(), actor, "RU", "9", "Физика")["options"][0]["sourceEditionId"] is None

    monkeypatch.setattr(publication, "authorize", lambda *_: actor)
    monkeypatch.setattr(publication, "require", lambda *_: None)
    monkeypatch.setattr(publication, "one", lambda *_: {"manifest": {"course": "physics-f9-return-f4"}})
    assert publication.edition(None, actor, "restricted")["manifest"]["course"] == "physics-f9-return-f4"
    monkeypatch.delenv("COURSES_PILOT_F1_OWNERS")
    with pytest.raises(Failure):
        publication.edition(None, actor, "restricted")
