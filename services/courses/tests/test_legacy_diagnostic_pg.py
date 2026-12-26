"""A queued pre-scope diagnostic cannot dispatch after an upgrade."""

# ruff: noqa: F811
from scripts.learning_lab.fixtures import lab_actors
from services.courses.learning import mastery
from services.courses.storage import connect
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)


def test_legacy_queued_diagnostic_is_rejected_before_native_dispatch(lab):
    client, edition, manifest = lab
    r = post(client, "/enrollments", {"editionId": edition,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    assert r.status_code == 200, r.text
    eid = r.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    provider = Provider()
    provider.question = None
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    before = client.get("/v2/courses" + path).json()
    response = post(client, path + "/turn", {"generation": before["generation"],
        "actionId": before["actionId"], "purpose": "message", "text": "Продолжим"}, before["version"])
    assert response.status_code == 200, response.text
    operation = response.json()["operationId"]
    with connect() as db:
        # Model the old durable command shape in this isolated test database.
        changed = db.execute("""UPDATE learning_mastery_commands SET payload=jsonb_set(payload,
            '{purpose}', '"diagnostic"'::jsonb) WHERE id=%s""", (operation,))
        assert changed.rowcount == 1
    calls = list(provider.calls)
    assert mastery.tick(provider=provider)
    after = client.get("/v2/courses" + path).json()
    assert provider.calls == calls
    assert after["lastAction"]["status"] == "rejected"
    assert after["lastAction"]["reason"] == "diagnostic_scope_unavailable"
    assert (after["actionId"], after["questionId"]) == (before["actionId"], before["questionId"])
