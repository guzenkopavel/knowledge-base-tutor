"""Adapter boundary tests with synthetic providers and isolated PostgreSQL tests."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from services.courses import companion_client
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import profiles as p
from services.courses.storage import connect
from services.courses.storage.ports import Actor
from services.user_profile.projection_models import ViewRequest

ACTORS = seed()["actors"]
TEACHER = ACTORS["teacher"]["subject_id"]
OTHER = ACTORS["alternate"]["subject_id"]
SCOPE = {"course": "physics-intro", "session": "meeting"}


def identity(key):
    who = ACTORS[key]
    return who["app_id"], who["tenant_id"], who["subject_id"]


@pytest.fixture
def providers(monkeypatch):
    routes = {"tenant": ACTORS["learner"]["tenant_id"], "agents": [TEACHER, OTHER]}
    for i, key in enumerate(["agent", "memory", "profile", "operator"]):
        routes[key] = f"http://127.0.0.1:{19100 + i}"
        routes[key + "_token"] = "test-" + key
    state = {"calls": [], "denied": set(), "initiative": False, "features": []}

    def send(request):
        path = request.url.path
        body = json.loads(request.content)
        state["calls"].append((path, body))
        if any(path.endswith(s) for s in state["denied"]):
            return httpx.Response(403, json={})
        if path.endswith("/bind"):
            return httpx.Response(200, json={"bound": True})
        if path.endswith("/resolve"):
            assert request.headers["X-Companion-Tenant"] == routes["tenant"]
            return httpx.Response(
                200,
                json={
                    "persona_id": path.split("/")[-2],
                    "base_revision": 3,
                    "variant_id": body.get("variant_id"),
                    "variant_revision": 1 if "variant_id" in body else None,
                    "card": {
                        "tone": {
                            "reasoning": "questions",
                            "initiative": "suggest",
                            "warmth": "warm",
                        }
                    },
                },
            )
        if path.endswith("/views"):
            assert request.headers["X-Expected-App"] == "a"
            assert request.headers["X-Expected-Tenant"] == routes["tenant"]
            ViewRequest.model_validate(body)
            assert body["fields"] == [
                "learning.format",
                "human.length",
                "human.explanation",
            ]
            if body["purpose"] == "initiative" and not state["initiative"]:
                return httpx.Response(403, json={})
            return httpx.Response(
                200,
                json={
                    "next_cursor": None,
                    "features": state["features"],
                    "expires_at": (
                        datetime.now(UTC) + timedelta(minutes=1)
                    ).isoformat(),
                },
            )
        if path.endswith("/sessions"):
            return httpx.Response(200, json={"session_id": "private"})
        if path.endswith("/course-context"):
            assert body["tokens"] == 1024
            return httpx.Response(
                200,
                json={
                    "packet_id": "packet",
                    "history": [{"text": "private"}],
                    "disputed": [],
                    "facts": [
                        {
                            "field": "learning.format",
                            "value": "один короткий пример",
                            "source": {"id": "ref", "rev": 1},
                        },
                        {
                            "field": "learning.format",
                            "value": "video",
                            "source": {"profile": True},
                        },
                        {"field": "psychotype", "value": "sensitive"},
                    ],
                },
            )
        assert path.endswith("/turn-inputs")
        return httpx.Response(200, json={})

    monkeypatch.setattr(companion_client, "_settings", lambda app: routes)
    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        monkeypatch.setattr(companion_client, "_transport", lambda: client)
        monkeypatch.setattr(p.companion, "_transport", lambda: client)
        yield state


def test_profile_axes_and_ambiguous_values(providers):
    actor = Actor(*identity("learner"), frozenset(["learn"]), 1)
    settings = p.Settings(mode="passive")
    length = {
        "field": "human.length",
        "value": "detailed",
        "kind": "stated_preference",
        "use": "apply_silently",
        "qualifier": {},
    }
    providers["features"] = [
        length,
        dict(length, field="human.explanation", value="example"),
        dict(length, field="learning.format", value="video", use="on_request"),
        dict(length, field="human.length", value="text"),
        dict(length, value="compact", qualifier={"when": "yesterday"}),
        dict(length, value="compact", use="may_ask"),
    ]
    assert p.prepare(actor, TEACHER, settings, **SCOPE).user == {
        "length": "detailed",
        "start": "example",
    }
    providers["features"].append(dict(length, value="compact"))
    assert p.prepare(actor, TEACHER, settings, **SCOPE).user == {"start": "example"}


def test_provider_projections_only_allow_explicit_preferences(providers):
    actor = Actor(*identity("learner"), frozenset(["learn"]), 1)
    settings = p.Settings(mode="passive")
    feature = {
        "field": "learning.format",
        "value": "audio",
        "kind": "stated_preference",
        "use": "apply_silently",
        "qualifier": {},
    }
    providers["features"] = [
        feature,
        dict(feature, use="on_request", value="video"),
        dict(feature, kind="hypothesis", value="text"),
    ]
    projection = p.prepare(
        actor,
        TEACHER,
        settings,
        **SCOPE,
        base_revision=3,
        variant_id="own",
        variant_revision=1,
    )
    assert projection.versions == (3, "own", 1)
    assert projection.user == {"format": "audio"}
    assert projection.memory == {"start": "example", "length": "compact"}
    assert projection.teacher == {
        "start": "question",
        "warmth": "warm",
        "initiative": "suggest",
    }
    assert "private" not in repr(projection)
    providers["denied"] = {"/views", "/turn-inputs"}
    failed = p.prepare(actor, TEACHER, settings, **SCOPE)
    assert not failed.memory and not failed.user
    assert not p.prepare(actor, TEACHER, settings, **SCOPE, base_revision=2).versions
    providers["calls"].clear()
    p.prepare(actor, TEACHER, settings, **SCOPE, purpose="initiative")
    p.prepare(actor, TEACHER, settings, **SCOPE, purpose="background")
    p.prepare(actor, TEACHER, p.Settings(personalization=False), **SCOPE)
    assert not providers["calls"]
    p.prepare(actor, TEACHER, p.Settings(), **SCOPE)
    assert [path.split("/")[-1] for path, _ in providers["calls"]] == [
        "bind",
        "resolve",
    ]


def test_language_channels():
    unknown = p.Settings()
    assert p.suitability(unknown, "audio", "en") == "probe"
    settings = p.Settings(
        reading=["ru", "en"],
        listening=["ru"],
        answer="ru",
        explanation="ru",
        subtitles=True,
    )
    assert p.suitability(settings, "text", "en") == "available"
    assert p.suitability(settings, "video", "en") == "alternative"
    assert p.suitability(settings, "video", "en", captions=["ru"]) == "available"


@pytest.fixture(scope="module")
def lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Enable the isolated PostgreSQL lab with LEARNING_LAB_TEST=1")
    old = os.environ.copy()
    try:
        bootstrap("profiles-tests")
        yield
    finally:
        os.environ.clear()
        os.environ.update(old)


@pytest.fixture
def learner(lab):
    with connect() as db, db.transaction(force_rollback=True):
        yield db, authorize(db, *identity("learner"), 1)


def signal(actor):
    return p.Signal("ref", "meeting", TEACHER, actor.owner, "rest", True)


def test_modes_cancel_offers_and_stale_jobs(learner, providers):
    db, actor = learner
    item = signal(actor)
    assert not p.enqueue(db, actor, item)
    active = p.configure(db, actor, 1, mode="proactive")
    for bad in (
        replace(item, author=identity("foreign")),
        replace(item, kind="quoted"),
        replace(item, permitted=False),
        replace(item, skill="psychotype"),
    ):
        assert not p.enqueue(db, actor, bad)
    assert p.enqueue(db, actor, item)
    assert not p.enqueue(db, actor, item)
    assert p.complete(db, actor, item)
    assert not p.complete(db, actor, item)
    assert p.hypotheses(db, actor, TEACHER)[0]["offer"] == "pending"
    delayed = replace(item, source="late")
    assert p.enqueue(db, actor, delayed)
    offer = {"source": item.source, "contact": item.contact, "course": SCOPE["course"]}
    denied = p.prepare(actor, TEACHER, active, **SCOPE, purpose="initiative")
    assert not p.offer(db, actor, TEACHER, **offer, projection=denied)
    providers["initiative"] = True
    projection = p.prepare(actor, TEACHER, active, **SCOPE, purpose="initiative")
    assert projection.initiative
    passive = p.configure(db, actor, active.version, mode="passive")
    assert passive.consent > active.consent
    assert p.hypotheses(db, actor, TEACHER)[0]["offer"] == "cancelled"
    assert not p.offer(db, actor, TEACHER, **offer, projection=projection)
    disabled = p.configure(db, actor, passive.version, mode="learning")
    assert not p.hypotheses(db, actor, TEACHER)
    p.configure(db, actor, disabled.version, mode="proactive")
    assert not p.complete(db, actor, delayed)
    assert not p.enqueue(db, actor, item)
    assert not p.hypotheses(db, actor, TEACHER)


def test_source_review_and_revocation(learner, providers):
    db, actor = learner
    item = signal(actor)
    active = p.configure(db, actor, 1, mode="proactive")
    providers["initiative"] = True
    assert p.enqueue(db, actor, item) and p.complete(db, actor, item)
    projection = p.prepare(actor, TEACHER, active, **SCOPE, purpose="initiative")
    offer = {"source": item.source, "contact": item.contact, "course": SCOPE["course"]}
    assert p.offer(db, actor, TEACHER, **offer, projection=projection)
    assert not p.offer(db, actor, TEACHER, **offer, projection=projection)
    assert not p.hypotheses(db, actor, OTHER)
    for action in ("decline", "correct", "dismiss"):
        [row] = p.hypotheses(db, actor, TEACHER)
        assert row["source"] == item.source and row["contact"] == item.contact
        if action == "dismiss":
            assert row["skill"] == "mean-speed"
        p.respond(db, actor, item.source, row["revision"], action, skill="mean-speed")
    assert not p.hypotheses(db, actor, TEACHER)
    fresh = replace(item, source="fresh")
    assert p.enqueue(db, actor, fresh) and p.complete(db, actor, fresh)
    p.withdraw(db, actor, fresh.source)
    assert not p.hypotheses(db, actor, TEACHER)
    assert not p.enqueue(db, actor, fresh)


def test_preference_precedence_and_expiry(learner, providers):
    db, actor = learner
    settings = p.configure(
        db,
        actor,
        1,
        mode="passive",
        preferences={"length": "compact"},
        trials={"audio": {"en": "difficult"}},
        listening=["en", "ru"],
    )
    assert p.suitability(p.load(db, actor), "audio", "en") == "alternative"
    p.request(
        db,
        actor,
        TEACHER,
        course=SCOPE["course"],
        session=None,
        values={"start": "question"},
    )
    p.request(
        db, actor, TEACHER, **SCOPE, values={"start": "watch", "questions": "none"}
    )
    projection = p.prepare(actor, TEACHER, settings, **SCOPE)
    chosen = p.choose(
        db,
        actor,
        TEACHER,
        **SCOPE,
        projection=projection,
        course_defaults={"start": "example"},
        observations={"psychotype": "sensitive", "length": "detailed"},
    )
    assert chosen.values["start"] == "watch" and chosen.reasons["start"] == "request"
    assert (
        chosen.reasons["length"] == "preference" and "psychotype" not in chosen.values
    )
    assert chosen.values["initiative"] == "wait"
    assert chosen.values["warmth"] == "warm"
    assert (
        p.choose(db, actor, TEACHER, **SCOPE, projection=projection).values["warmth"]
        == "neutral"
    )
    constrained = p.choose(
        db, actor, TEACHER, **SCOPE, allowed={"start": ["independent"]}
    )
    assert "start" in constrained.unavailable and "start" not in constrained.values
    p.end_session(db, actor, "meeting")
    assert p.choose(db, actor, TEACHER, **SCOPE).reasons["start"] == "agreement"
    assert (
        p.choose(
            db, actor, TEACHER, **SCOPE, course_defaults={"start": "example"}
        ).values["start"]
        == "example"
    )
    wrong = p.prepare(actor, TEACHER, settings, **SCOPE)
    assert "start" not in p.choose(db, actor, OTHER, **SCOPE, projection=wrong).values
    p.configure(db, actor, settings.version, personalization=False)
    assert set(
        p.choose(db, actor, TEACHER, **SCOPE, projection=wrong).reasons.values()
    ) == {"neutral"}


def test_owner_and_teacher_boundaries(learner):
    db, actor = learner
    p.configure(db, actor, 1, mode="passive", reading=["en"])
    for key in ("foreign", "other_tenant", "peer"):
        other = authorize(db, *identity(key), 1)
        assert p.load(db, other) == p.Settings()
    with pytest.raises(Failure):
        p.choose(db, actor, identity("peer")[2], **SCOPE)
    with pytest.raises(Failure):
        p.configure(db, actor, 1, reading=["fr"])
    with pytest.raises(Failure):
        p.configure(db, actor, 2, preferences={"psychotype": "unknown"})
    db.execute("UPDATE accounts SET revoked=true WHERE subject_id=%s", (TEACHER,))
    with pytest.raises(Failure):
        p.choose(db, actor, TEACHER, **SCOPE)


def test_passive_signal_and_lost_authorization(learner):
    db, actor = learner
    p.configure(db, actor, 1, mode="passive")
    item = signal(actor)
    assert p.enqueue(db, actor, item)
    assert not p.complete(db, actor, replace(item, permitted=False))
    assert not p.complete(db, actor, item)
    second = replace(item, source="ref-2")
    assert p.enqueue(db, actor, second) and p.complete(db, actor, second)
    [row] = p.hypotheses(db, actor, TEACHER)
    assert row["offer"] == "none"
    before = db.execute("SELECT count(*) FROM learning_observations").fetchone()
    p.withdraw(db, actor, second.source)
    assert not p.hypotheses(db, actor, TEACHER)
    assert db.execute("SELECT count(*) FROM learning_observations").fetchone() == before


def test_offline_and_stale_turn(learner, providers):
    db, actor = learner
    settings = p.configure(db, actor, 1, mode="passive")
    projection = p.prepare(actor, TEACHER, settings, **SCOPE)
    projection.expires = datetime.now(UTC) - timedelta(seconds=1)
    assert not p.choose(db, actor, TEACHER, projection=projection, **SCOPE).values.get(
        "start"
    )
    providers["denied"] = {"/resolve"}
    fallback = p.prepare(actor, TEACHER, settings, **SCOPE)
    assert not fallback.memory and not fallback.user and not fallback.teacher
    p.request(db, actor, TEACHER, **SCOPE, values={"start": "example"})
    result = p.choose(db, actor, TEACHER, projection=fallback, **SCOPE)
    assert result.values["start"] == "example" and result.reasons["warmth"] == "neutral"
