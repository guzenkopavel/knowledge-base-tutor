from copy import deepcopy

import pytest

from latency_mentor_evidence import (check_persona_packet, DialogueProvenanceError,
                                    ProfileProvenanceUnconfirmed)
from services.common.course_units import unit_id, unit_tag


def fixture():
    def ref(name):
        return {"id": name, "rev": 1}
    def message(role, text, event_id):
        return {"meta": {"role": role, "speaker": "mentor" if role == "agent" else "learner",
                         "origin": "conversation", "event_id": event_id},
                "data": {"kind": "message", "stage": "generated" if role == "agent" else "final_input",
                         "text": text}}
    def delivery(target, length):
        return {"meta": {"role": "agent", "speaker": "mentor", "origin": "conversation"},
                "data": {"kind": "delivery", "target": target | {"authority": "opaque"},
                         "confirmed": "shown", "prefix_chars": length}}
    tag = unit_tag(unit_id("promise", 1, 1))
    events = {"promise": message("agent", "I will give one example.", "promise"),
              "pd": delivery(ref("promise"), 24),
              "unit": message("agent", "Example.", "unit." + tag + ".suffix"),
              "ud": delivery(ref("unit"), 8), "user": message("user", "Hello.", "user")}
    events["pd"]["data"]["prefix_chars"] = len(events["promise"]["data"]["text"])
    packet = {"facts": [], "history": [{"role": "user", "text": "Hello.", "source": ref("user")}],
              "commitments": [{"id": "promise", "source": ref("promise"), "delivery": ref("pd"),
                  "text": "I will give one example.", "promised": 1, "fulfilled": 1,
                  "evidence": [{"source": ref("unit"), "delivery": ref("ud")}]}]}
    class DB:
        def execute(self, sql, params):
            app, tenant, subject, persona, scene, branch, source, rev = params
            row = ("session", "turn", events[source]) if (subject, persona, scene, branch, rev) == (
                "learner", "mentor", "", "main", 1) and source in events else None
            class Result:
                def fetchone(self): return row
            return Result()
    return packet, events, DB()


def check(db, packet, **kwargs):
    return check_persona_packet(db, packet, subject="learner", persona="mentor", **kwargs)


def test_own_confirmed_promise_and_unit():
    packet, _, db = fixture()
    assert check(db, packet) == {"commitments": 1, "evidence": 1, "verifiedReferences": 5}


@pytest.mark.parametrize("mutation,reason", [
    ("marker", "foreign_marker"), ("speaker", "wrong_event_kind_or_role"),
    ("target", "delivery_mismatch"), ("prefix", "delivery_mismatch"),
    ("fragment", "fragment_credit"), ("credit", "invalid_promise"),
    ("unit", "foreign_unit"), ("duplicate", "duplicate_evidence"),
    ("promise_fragment", "fragment_promise"),
])
def test_rejects_untrusted_evidence(mutation, reason):
    p, e, db = fixture()
    c = p["commitments"][0]
    if mutation == "marker": p["history"][0]["text"] += " Maple 57"
    if mutation == "speaker": e["promise"]["meta"]["speaker"] = "tutor"
    if mutation == "target": e["pd"]["data"]["target"]["id"] = "other"
    if mutation == "prefix": e["pd"]["data"]["prefix_chars"] = 1
    if mutation == "fragment": e["unit"]["meta"]["event_id"] = "fragment.unit"
    if mutation == "credit": c["fulfilled"] = 2
    if mutation == "unit": e["unit"]["meta"]["event_id"] = "unit.wrong.suffix"
    if mutation == "duplicate": c["evidence"].append(deepcopy(c["evidence"][0]))
    if mutation == "promise_fragment": e["promise"]["meta"]["event_id"] = "fragment.promise"
    with pytest.raises(DialogueProvenanceError, match=reason):
        check(db, p, forbidden=("Maple 57",))


def test_cross_scope_and_shared_profile_are_distinct():
    packet, _, db = fixture()
    with pytest.raises(DialogueProvenanceError, match="foreign_or_missing_source"):
        check_persona_packet(db, packet, subject="other", persona="mentor")
    packet["facts"] = [{"field": "learning.language", "value": "русском",
                        "source": {"id": "view", "rev": 1, "profile": True}}]
    with pytest.raises(ProfileProvenanceUnconfirmed, match="profile_snapshot_required"):
        check(db, packet)


def test_same_credit_cannot_count_for_two_promises():
    packet, _, db = fixture()
    packet["commitments"].append(deepcopy(packet["commitments"][0]))
    with pytest.raises(DialogueProvenanceError, match="duplicate_evidence"):
        check(db, packet)


@pytest.mark.parametrize("part", ["history", "commitment"])
def test_unconfirmed_profile_does_not_hide_foreign_evidence(part):
    packet, _, db = fixture()
    packet["facts"] = [{"field": "learning.language", "value": "русском",
                        "source": {"id": "view", "rev": 1, "profile": True}}]
    if part == "history":
        packet["history"][0]["source"]["id"] = "foreign"
    else:
        packet["commitments"][0]["source"]["id"] = "foreign"
        packet["commitments"][0]["id"] = "foreign"
    with pytest.raises(DialogueProvenanceError, match="foreign_or_missing_source"):
        check(db, packet)


def profile_fixture():
    from contextlib import nullcontext
    from datetime import datetime, timezone
    import hashlib
    import json

    request = {"read_id": "read", "purpose": "direct_answer", "mode": "live",
               "as_of": "2026-01-01T00:00:00+00:00", "known_at": "2026-01-01T00:00:00+00:00",
               "scope": {"tenant": "demo", "user": "learner", "persona": "mentor",
                         "relation": "relation", "channel": "web", "audience": "private",
                         "scene": None, "branch": "main"}}
    from services.user_profile.projection_models import ViewRequest
    wire = ViewRequest.model_validate(request).model_dump(mode="json", by_alias=True, exclude_unset=True)
    wire["purpose"] = "direct_answer"
    digest = hashlib.sha256(json.dumps(wire, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=False).encode()).digest()
    fact = {"field": "human.language", "value": "ru",
            "source": {"id": "claim", "rev": 2, "profile": True}}
    packet = {"packet_id": "packet", "facts": [fact], "history": [], "commitments": []}
    data = {"request": request, "snapshot": ("memory", "read", digest, 5, 3, "grant", True),
            "state": (5, {"readers": {"mode": "product_policy"}, "excluded_fields": []}),
            "grant": ("grant", ["human.language"]),
            "definitions": ([{"field": "human.language", "value_type": "string",
                               "allowed_values": [], "accept_hypothesis": False}],),
            "claim": ({"field": "human.language", "value": "ru", "kind": "stated_fact"},
                      {}, "active", 4, datetime(2025, 1, 1, tzinfo=timezone.utc), {"type": "setting"}),
            "conflict": (0,)}
    class Result:
        def __init__(self, row): self.row = row
        def fetchone(self): return self.row
    class Memory:
        def execute(self, sql, params):
            assert params == ("packet", "a", "demo", "learner", "mentor", "", "main")
            return Result((data["request"], "snapshot", 5, 3, b"x" * 32, "relation"))
    class Owner:
        def transaction(self): return nullcontext()
        def execute(self, sql, params=None):
            if sql.startswith("SET TRANSACTION"): return Result(None)
            if "user_profile_projection_snapshots" in sql: return Result(data["snapshot"])
            if "user_profile_state" in sql: return Result(data["state"])
            if "user_profile_projection_grants" in sql: return Result(data["grant"])
            if "profile_dictionary_revisions" in sql: return Result(data["definitions"])
            if "SELECT count(*)" in sql: return Result(data["conflict"])
            if "user_profile_claims" in sql: return Result(data["claim"])
            raise AssertionError("unexpected query")
    return packet, data, Memory(), Owner()


def test_owner_snapshot_confirms_shared_profile_without_persona_event():
    packet, _, memory, owner = profile_fixture()
    assert check(memory, packet, profile_db=owner) == {
        "commitments": 0, "evidence": 0, "verifiedReferences": 0}


def test_profile_hash_uses_owner_wire_normalization():
    from latency_mentor_evidence import _profile_request_hash
    from services.user_profile.projection_models import ViewRequest
    _, data, _, _ = profile_fixture()
    request = data["request"]
    wire = ViewRequest.model_validate(request).model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert wire["as_of"].endswith("Z") and request["as_of"].endswith("+00:00")
    assert _profile_request_hash(request) == data["snapshot"][2]
    assert _profile_request_hash(wire) == data["snapshot"][2]
    assert _profile_request_hash({**request, "read_id": "other"}) != data["snapshot"][2]


@pytest.mark.parametrize("case", ["excluded", "inactive", "temporal", "memory", "import", "future"])
def test_profile_requires_current_authorized_basis(case):
    packet, data, memory, owner = profile_fixture()
    if case == "excluded": data["state"][1]["excluded_fields"] = ["human.language"]
    else:
        fact, qualifier, status, version, created, basis = data["claim"]
        if case == "inactive": status = "retracted"
        if case == "temporal": fact["effective_until"] = "2025-12-31T00:00:00Z"
        if case in ("memory", "import"): basis = {"type": case}
        if case == "future": version = 6
        data["claim"] = fact, qualifier, status, version, created, basis
    with pytest.raises((ProfileProvenanceUnconfirmed, DialogueProvenanceError)):
        check(memory, packet, profile_db=owner)


@pytest.mark.parametrize("case", ["valid", "hash", "scope", "snapshot", "value", "revision"])
def test_pinned_owner_projection_is_required_for_memory_basis(case):
    from types import SimpleNamespace
    packet, data, memory, owner = profile_fixture()
    claim = data["claim"]
    data["claim"] = (*claim[:-1], {"type": "memory", "proofs": ["proof"]})
    def fetch(scope, request, snapshot):
        assert scope == ("a", "demo", "learner", "mentor")
        assert request == data["request"] and snapshot == "snapshot"
        feature = dict(view_id="claim", revision=2, field="human.language", value="ru", qualifier={},
                       use="on_request")
        if case == "value": feature["value"] = "en"
        if case == "revision": feature["revision"] = 3
        return SimpleNamespace(scope=scope if case != "scope" else ("a", "demo", "other", "mentor"),
            snapshot=snapshot if case != "snapshot" else "other", version=5, dictionary=3,
            value_hash=b"x" * 32 if case != "hash" else b"y" * 32, features=(feature,))
    if case == "valid":
        assert check(memory, packet, profile_db=owner, profile_fetch=fetch)["verifiedReferences"] == 0
    else:
        with pytest.raises(DialogueProvenanceError, match="profile_projection_mismatch"):
            check(memory, packet, profile_db=owner, profile_fetch=fetch)


def test_pinned_fetch_rejects_untrusted_endpoints_before_network(monkeypatch, tmp_path):
    from latency_mentor_evidence import fetch_pinned_profile
    monkeypatch.setenv("LATENCY_ARM", "D")
    monkeypatch.setenv("USER_PROFILE_API_URL", "http://example.invalid:19943")
    monkeypatch.setenv("MEMORY_PROFILE_ROUTES_FILE", str(tmp_path / "route.json"))
    with pytest.raises(ProfileProvenanceUnconfirmed, match="profile_projection_unconfirmed"):
        fetch_pinned_profile(("a", "demo", "learner", "mentor"), {}, "snapshot")


@pytest.mark.parametrize("case", ["conflict", "omitted", "disputed", "may_ask", "wrong_revision", "qualifier"])
def test_profile_rejects_owner_conflicts_and_unavailable_features(case):
    from types import SimpleNamespace
    packet, data, memory, base_owner = profile_fixture()
    packet["facts"] = [{"field": "music.instrument", "value": "альт",
                        "source": {"id": "claim1", "rev": 2, "profile": True}}]
    data["definitions"] = ([{"field": "music.instrument", "value_type": "string",
                             "allowed_values": [], "accept_hypothesis": False}],)
    data["grant"] = ("grant", ["music.instrument"])
    claim = data["claim"]
    qualifier = {"domain": "other"} if case == "qualifier" else {}
    data["claim"] = ({"field": "music.instrument", "value": "альт", "kind": "stated_fact"},
                     qualifier, "disputed" if case == "disputed" else "active",
                     *claim[3:-1], {"type": "memory"})
    if case == "conflict": data["conflict"] = (1,)
    def fetch(scope, request, snapshot):
        feature = dict(view_id="claim1", revision=2, field="music.instrument", value="альт",
                       qualifier=qualifier, use="on_request")
        if case == "may_ask": feature["use"] = "may_ask"
        if case == "wrong_revision": feature["revision"] = 3
        return SimpleNamespace(scope=scope, snapshot=snapshot, version=5, dictionary=3,
            value_hash=b"x" * 32, features=[] if case == "omitted" else [feature])
    with pytest.raises((DialogueProvenanceError, ProfileProvenanceUnconfirmed)):
        check(memory, packet, profile_db=base_owner, profile_fetch=fetch)


@pytest.mark.parametrize("case,error", [
    ("stale", ProfileProvenanceUnconfirmed), ("expired", ProfileProvenanceUnconfirmed),
    ("conflict", ProfileProvenanceUnconfirmed), ("foreign", DialogueProvenanceError),
    ("value", DialogueProvenanceError), ("grant", DialogueProvenanceError),
    ("scope", DialogueProvenanceError), ("no_owner", ProfileProvenanceUnconfirmed),
])
def test_profile_snapshot_rejects_unproven_or_foreign(case, error):
    packet, data, memory, owner = profile_fixture()
    if case == "stale": data["state"] = (6, data["state"][1])
    if case == "expired": data["snapshot"] = (*data["snapshot"][:-1], False)
    if case == "conflict": data["conflict"] = (1,)
    if case == "foreign": data["snapshot"] = ("memory", "other", *data["snapshot"][2:])
    if case == "value": packet["facts"][0]["value"] = "en"
    if case == "grant": data["grant"] = ("grant", ["other.field"])
    if case == "scope": data["request"]["scope"]["persona"] = "tutor"
    if case == "no_owner": owner = None
    with pytest.raises(error): check(memory, packet, profile_db=owner)


def test_profile_does_not_mask_foreign_commitment_with_owner():
    packet, _, memory, owner = profile_fixture()
    packet["commitments"] = [{"source": {"id": "foreign", "rev": 1}, "promised": 1,
                              "fulfilled": 0, "id": "foreign", "evidence": []}]
    # The event check runs before any profile snapshot access.
    class MissingEvent:
        def execute(self, *_):
            class Result:
                def fetchone(self): return None
            return Result()
    with pytest.raises(DialogueProvenanceError, match="foreign_or_missing_source"):
        check(MissingEvent(), packet, profile_db=owner)
