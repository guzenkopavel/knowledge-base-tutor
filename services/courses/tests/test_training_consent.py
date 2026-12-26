"""A trusted assessment can become training only after a scoped choice."""
# ruff: noqa: F811
from scripts.learning_lab.fixtures import lab_actors
from services.courses.http.auth import resolve
from services.courses.learning import mastery, work
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)


def test_assessment_consent_is_scoped_and_not_delivery(lab):
    client, edition, manifest = lab
    enrolled = post(client, "/enrollments", {
        "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    })
    assert enrolled.status_code == 200, enrolled.text
    eid = enrolled.json()["resourceId"]
    provider = Provider()
    pid, placement = next((k, p) for k, p in manifest["placements"].items() if p["purpose"] == "assess")
    original_result = provider.result

    def result(*args, **kwargs):
        response = original_result(*args, **kwargs)
        response["state"]["active_module_id"] = placement["goal"]
        return response

    provider.result = result
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"

    def view():
        return client.get("/v2/courses" + path).json()

    initial = view()
    assert initial["trainingConsent"] is None
    # Fixture for a server-selected, independently approved assessment.
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        e, b = mastery.binding(db, actor, eid, lock=True)
        old = e["state"].pop("attempt", None)
        if old:
            db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (old,))
        goal = manifest["goals"][placement["goal"]]
        criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in goal["criteria"]}
        attempt = work.begin(db, e, step="mastery", variant="approved", revision=1,
                             family=b["id"], mode="assessment", subject="motion.v1",
                             evaluation_ref=pid, criteria=criteria, context={
                                 "binding": b["id"], "goal": placement["goal"], "question": initial["questionId"]})
        e["state"]["attempt"] = attempt
        work.event(db, e, "fixture-assessment", {})
    current = view()
    assert current["trainingConsent"]["status"] == "available"
    question = {"generation": current["generation"], "actionId": current["actionId"],
                "questionId": current["questionId"], "text": "Дай ответ", "answers": {}}
    assert post(client, path + "/turn", {**question, "purpose": "help"},
                current["version"]).status_code == 409
    assert post(client, path + "/turn", {**question, "questionId": None, "purpose": "message"},
                current["version"]).status_code == 409
    assert view()["prompt"] == current["prompt"]  # A neutral reread needs no model turn.
    body = {"generation": current["generation"], "actionId": current["actionId"], "decision": "decline"}
    consent = path + "/training-consent"
    assert post(client, consent, {**body, "generation": 99}, current["version"]).status_code == 409
    key = uid()
    declined = post(client, consent, body, current["version"], key)
    assert declined.status_code == 200, declined.text
    assert post(client, consent, body, current["version"], key).json() == declined.json()
    assert view()["trainingConsent"]["status"] == "declined"
    accepted = post(client, consent, {**body, "decision": "accept"}, current["version"])
    assert accepted.status_code == 200, accepted.text
    assert view()["trainingConsent"]["status"] == "accepted"
    assert post(client, consent, body, current["version"]).status_code == 409
    with connect() as db:
        assert db.execute("SELECT mode,assistance FROM learning_attempts WHERE id=%s", (attempt,)).fetchone() == (
            "training", {})
        assert db.execute("SELECT count(*) FROM learning_mastery_delivery WHERE binding=%s", (b["id"],)).fetchone()[0] == 0
        db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s", (b["id"],))
    newer = view()
    assert newer["trainingConsent"]["status"] == "available"
    assert post(client, consent, {**body, "decision": "accept"}, current["version"]).status_code == 409
    assert post(client, consent, {**body, "decision": "accept"}, newer["version"]).status_code == 200
    assert view()["trainingConsent"]["status"] == "accepted"
