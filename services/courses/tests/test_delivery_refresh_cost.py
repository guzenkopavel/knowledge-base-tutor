"""Regression tests for the existing delivery refresh. No network or database."""
import pytest

from services.courses.companion_client import Companion, CompanionError
from services.courses.contracts import Failure
from services.courses.interaction.delivery import _check_packet, basis


@pytest.fixture
def delivery(monkeypatch):
    cfg = {name: "http://127.0.0.1:1" for name in ("operator", "memory", "agent")}
    cfg.update(tenant="demo", agents=["tutor"])
    monkeypatch.setattr("services.courses.companion_client._settings", lambda app: cfg)
    state = {"operator": True, "profile": True, "foreign": False, "calls": []}
    packet = {"history": [{"source": {"id": "old", "rev": 1}, "role": "user", "text": "old"}],
              "facts": [], "commitments": [], "disputed": []}
    client = Companion("a", "demo", "student", "tutor", None, "lesson")
    sid = "session-for-" + client.key
    ref = {"scope": client.key, "id": sid}
    content = {"memory_ref": ref, "basis": basis(packet), "frozen_projection": False}

    def post(self, name, path, body, key=None, timeout=15):
        state["calls"].append((name, path))
        if name == "operator":
            if not state["operator"]:
                raise CompanionError(403)
            return {"bound": True}
        if path == "/v1/sessions":
            return {"session_id": sid}
        if path != "/v1/sessions/" + sid + "/turn-inputs" and path != "/v1/sessions/" + sid + "/course-context":
            raise CompanionError(403)
        if not state["profile"]:
            raise CompanionError(409)
        if path.endswith("/turn-inputs"):
            if body["packet_id"] != "fresh":
                raise CompanionError(409)
            return {}
        own = {"source": {"id": "shown", "rev": 1}, "role": "agent", "text": "reply"}
        if state["foreign"]:
            own["source"] = {"id": "foreign", "rev": 1}
        return dict(packet, history=packet["history"] + [own], packet_id="fresh")

    monkeypatch.setattr(Companion, "_post", post)
    return client, ref, content, state


def refresh(delivery):
    client, _, content, _ = delivery
    return _check_packet(client, {"packet_id": "old", "shown_at": True},
                         content, ({"id": "shown", "rev": 1},))


def test_own_shown_refresh_rechecks_current_authority(delivery):
    assert refresh(delivery) == "fresh"
    calls = delivery[3]["calls"]
    assert [name for name, _ in calls] == ["memory", "operator", "memory", "memory", "memory"]
    assert calls[-1][1].endswith("/turn-inputs")


@pytest.mark.parametrize("change", ["operator", "profile", "foreign"])
def test_refresh_refuses_changed_authority_or_foreign_delivery(delivery, change):
    delivery[3][change] = change == "foreign"
    with pytest.raises((Failure, CompanionError)):
        refresh(delivery)


def test_mismatched_reference_is_never_used_as_authority(delivery):
    client, ref, content, state = delivery
    wrong = dict(ref, scope="other-scope", id="other-session")
    assert not client.validate_reference(wrong, "old")
    assert state["calls"] == []
    # The existing fallback may reauthorize with the correctly scoped session.
    content["memory_ref"] = wrong
    assert refresh(delivery) == "fresh"
    assert all("other-session" not in path for _, path in state["calls"])


def test_wrong_session_id_is_rejected(delivery):
    _, ref, content, _ = delivery
    content["memory_ref"] = dict(ref, id="other-session")
    with pytest.raises(CompanionError):
        refresh(delivery)
