"""Opt-in smoke against the lab owners, never the default companion config."""

import os
from dataclasses import replace

import pytest

from scripts.learning_lab.companions import ACTORS, APP, CONFIG, TEACHERS, TENANT, USER
from services.courses.learning import profiles
from services.courses.storage import Actor


@pytest.mark.skipif(
    os.getenv("LAB_COMPANIONS_TEST") != "1", reason="Requires the running demo stand"
)
def test_real_profiles(monkeypatch):
    monkeypatch.setenv("COURSES_COMPANION_CONFIG", str(CONFIG))
    monkeypatch.setenv("COURSES_CONTEXT_TIMEOUT", "12")
    monkeypatch.setenv("COURSES_PROFILE_TIMEOUT", "12")
    actor = Actor(APP, TENANT, USER, frozenset(["learn"]), 1)
    settings = profiles.Settings(mode="proactive")
    scope = {"course": "physics-intro", "session": "follow-up"}
    vera, ilya = TEACHERS
    first = profiles.prepare(actor, vera, settings, **scope)
    assert first.versions == (1, None, None)
    assert first.teacher == {
        "warmth": "warm",
        "length": "balanced",
        "start": "question",
    }
    assert first.memory == {"start": "example", "length": "compact"}
    assert first.user == {"length": "detailed"}
    assert not first.matches(actor, ilya, settings, **scope)
    assert first.matches(actor, vera, settings, **scope)
    assert not first.matches(actor, vera, settings, **scope)
    second = profiles.prepare(actor, ilya, settings, **scope)
    assert second.teacher == {
        "warmth": "reserved",
        "length": "compact",
        "start": "example",
    }
    assert second.user == first.user and not second.memory
    assert profiles.prepare(
        actor, vera, settings, purpose="initiative", **scope
    ).initiative
    assert not profiles.prepare(
        actor, ilya, settings, purpose="initiative", **scope
    ).initiative
    for denied in (
        replace(actor, subject=ACTORS["peer"]["subject_id"]),
        replace(actor, tenant=ACTORS["other_tenant"]["tenant_id"]),
        replace(actor, app="b"),
    ):
        reduced = profiles.prepare(denied, vera, settings, **scope)
        assert not (
            reduced.versions or reduced.user or reduced.teacher or reduced.memory
        )
