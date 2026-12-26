"""A proved unchanged terminal failure permits an explicit new turn only."""

# ruff: noqa: F811
from scripts.learning_lab.fixtures import lab_actors
from services.courses.learning import mastery
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)


def test_diagnostic_and_text_answer_are_explicit_worker_intents(lab, monkeypatch):
    from services.courses.learning import lesson_assessment

    client, edition, manifest = lab
    enrolled = post(client, "/enrollments", {"editionId": edition,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    assert enrolled.status_code == 200
    eid = enrolled.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    provider = Provider()
    provider.question = None
    original = provider.result

    def result(*args, **kwargs):
        response = original(*args, **kwargs)
        response["state"].update(active_module_id="observe", text_prompt={
            "action_id": "ready-prompt", "prompt": "Готовы начать?"})
        return response

    provider.result = result
    goal = next(iter(manifest["goals"]))
    goals = [{"goalId": goal, "title": manifest["goals"][goal]["title"]}]
    monkeypatch.setattr(lesson_assessment, "diagnostic_goals", lambda *_: goals)
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    view = lambda: client.get("/v2/courses" + path).json()
    state = view()
    base = {"generation": state["generation"], "actionId": state["actionId"]}
    reply = post(client, path + "/turn", {**base, "purpose": "message", "text": "Да"}, state["version"])
    assert reply.status_code == 200 and mastery.tick(provider=provider)
    assert "text_answer" not in provider.calls[-1][2]
    state = view()
    base = {"generation": state["generation"], "actionId": state["actionId"]}
    denied = post(client, path + "/turn", {**base, "purpose": "text_answer", "text": "Да"}, state["version"])
    assert denied.status_code == 409
    reply = post(client, path + "/turn", {**base, "purpose": "diagnostic", "text": ""}, state["version"])
    assert reply.status_code == 200 and mastery.tick(provider=provider)
    assert provider.calls[-1][2]["diagnostic"] is True
    assert provider.calls[-1][2]["diagnostic_goals"] == goals
    assert "text_answer" not in provider.calls[-1][2]

    state = view()
    reply = post(client, path + "/turn", {"generation": state["generation"],
        "actionId": state["actionId"], "purpose": "diagnostic", "text": ""}, state["version"])
    assert reply.status_code == 200
    before = len(provider.calls)
    goals = [{"goalId": "different", "title": "Другая цель"}]
    assert mastery.tick(provider=provider)
    assert len(provider.calls) == before  # Changed authorization cannot dispatch.
    assert view()["lastAction"]["reason"] == "diagnostic_scope_unavailable"


def test_terminal_failure_does_not_confirm_or_replay_quarantined_text(lab):
    client, edition, manifest = lab
    enrolled = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert enrolled.status_code == 200
    eid = enrolled.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    provider.question = None
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    initial = view()
    body = {
        "generation": initial["generation"],
        "actionId": initial["actionId"],
        "purpose": "message",
        "text": "Объясни ещё раз",
    }
    key = uid()
    accepted = post(client, path + "/turn", body, initial["version"], key)
    assert accepted.status_code == 200
    operation = accepted.json()["operationId"]
    with connect() as db:
        state = db.execute(
            "SELECT snapshot->'state' FROM learning_mastery_bindings WHERE enrollment=%s",
            (eid,),
        ).fetchone()[0]
        original_payload = db.execute(
            "SELECT payload FROM learning_mastery_commands WHERE id=%s", (operation,)
        ).fetchone()[0]
    calls = []

    def failed(*args, **kwargs):
        calls.append(kwargs["command_id"])
        return {
            "status": "failed",
            "unchanged": True,
            "state": state,
            "events": [
                {
                    "event_id": "quarantined",
                    "cursor": 100,
                    "type": "content",
                    "data": {"text": "Закрытый текст"},
                }
            ],
        }

    provider.turn = failed
    assert mastery.tick(provider=provider)
    assert client.get("/v2/courses/operations/" + key).json()["state"] == "rejected"
    current = view()
    assert current["lastAction"] == {
        "kind": "turn",
        "purpose": "message",
        "status": "rejected",
        "reason": "native_failed_unchanged",
    }
    with connect() as db:
        assert (
            db.execute(
                "SELECT payload FROM learning_mastery_commands WHERE id=%s",
                (operation,),
            ).fetchone()[0]
            == original_payload
        )
    assert (
        current["status"] == initial["status"]
        and current["actionId"] == initial["actionId"]
    )
    assert "Закрытый текст" not in str(current)
    assert not mastery.tick(provider=provider) and len(calls) == 1
    provider.turn = lambda *a, **kw: {
        "status": "failed",
        "unchanged": False,
        "state": state,
        "events": [],
    }
    retry = uid()
    assert (
        post(client, path + "/turn", body, current["version"], retry).status_code == 200
    )
    assert mastery.tick(provider=provider)
    assert (
        client.get("/v2/courses/operations/" + retry).json()["state"]
        == "requires_review"
    )
    assert view()["status"] == "requires_review"
    assert view()["lastAction"]["reason"] is None
