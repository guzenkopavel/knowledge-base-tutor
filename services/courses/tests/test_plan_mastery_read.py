"""Reading the HTTP plan must not consume or fence the next live command."""

# ruff: noqa: F811
import os

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.programs import mastery_programs
from scripts.learning_lab.web import application
from services.courses.http.auth import resolve
from services.courses.learning import mastery, mastery_guard, meeting_review, work
from services.courses.learning.tool_sources import ASSESSMENT_FAMILIES
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import Provider, post


def test_plan_does_not_read_a_queued_binding(library_lab, monkeypatch):
    edition = library_lab
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
    monkeypatch.setattr(mastery_guard, "visible", lambda *_: True)
    client = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    assert login.status_code == 200
    client.headers["x-csrf-token"] = login.json()["csrf"]
    manifest = mastery_programs()["physics-intro"]
    response = post(client, "/enrollments", {
        "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    provider = Provider()
    assert mastery.tick(provider=provider)
    assert mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"
    state = client.get("/v2/courses" + path).json()
    reads = []

    def read_schedule(_adapter, binding):
        reads.append(binding)
        return {"next": None, "reviews": []}

    from services.courses.engine.deeptutor.mastery import MasteryAdapter

    # This fake provider does not install a native guard. Guard and native
    # lock behavior are tested separately against their actual implementations.
    monkeypatch.setattr(mastery_guard, "read_guard", lambda *_: None)
    monkeypatch.setattr(MasteryAdapter, "read_schedule", read_schedule)
    assert client.get("/v2/courses/plan").status_code == 200
    assert len(reads) == 1
    answer = {"generation": state["generation"], "actionId": state["actionId"],
              "questionId": state["questionId"], "purpose": "answer", "text": "1,67 м/с",
              "answers": {}, "baseRevision": 0}
    response = post(client, path + "/turn", answer, state["version"])
    assert response.status_code == 200, response.text
    assert client.get("/v2/courses/plan").status_code == 200
    assert len(reads) == 1
    provider.question = {**provider.question, "question_id": "next-private-question"}
    assert mastery.tick(provider=provider)
    assert provider.calls[-1][0] == "turn"
    current = client.get("/v2/courses" + path).json()
    assert current["questionId"] and current["questionId"] != state["questionId"]
    _review_while_question_open(client, eid, current, manifest)


def _review_while_question_open(client, eid, current, manifest):
    """An earlier pinned submission can be reviewed without changing the live card."""
    boundary, submission, operation = uid(), uid(), uid()
    step = manifest["steps"]["probe"]
    placement = next(p for p in step["placements"] if manifest["placements"][p]["purpose"] == "assess")
    criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        enrollment = work.owner(db, actor, eid)
        _, binding = mastery.binding(db, actor, eid)
        before = enrollment["state"].copy()
        attempt = uid()
        context = {"editionId": enrollment["edition_id"],
                   "goal": manifest["placements"][placement]["goal"], "reviewStep": "probe",
                   "eligibleCriteria": sorted(criteria), "method": step["method"],
                   "view": step["view"], "recommended": step["placements"]}
        db.execute("""INSERT INTO learning_attempts(id,enrollment,step,variant,variant_revision,
            family,mode,subject_type,evaluation_ref,criteria,context,closed)
            VALUES(%s,%s,'probe',%s,%s,%s,'assessment',%s,%s,%s,%s,true)""",
            (attempt, eid, step["variant"]["id"], step["variant"]["revision"],
             ASSESSMENT_FAMILIES[step["variant"]["id"]], step["type"], placement,
             Jsonb(criteria), Jsonb(context)))
        historical = work.one(db, "SELECT * FROM learning_attempts WHERE id=%s", (attempt,))
        _, rev = work.save(db, historical, {
            "baseRevision": 0, "parts": {"criterion:stop": "1 до 3 с"},
            "attachments": [], "input": "text", "confirmed": True, "acceptedEditIds": []})
        mastery._store_receipt(db, actor, uid(), uid(), operation, enrollment["version"], "confirmed", eid)
        conditions = {"binding": binding["id"], "meetingId": boundary, "generation": enrollment["generation"],
                      "editionId": enrollment["edition_id"], "accountRevision": actor.revision,
                      "goal": manifest["placements"][placement]["goal"],
                      "criterionParts": {"stop": "criterion:stop"}, "teacher": enrollment["teacher"]}
        db.execute("""INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions)
            VALUES(%s,%s,%s,%s,%s)""", (submission, attempt, rev, operation, Jsonb(conditions)))
        meeting_review.capture(db, enrollment, boundary, [])
        captured = meeting_review.row(db, "SELECT * FROM learning_review_boundaries WHERE meeting=%s", (boundary,))
        assert meeting_review._lineage(db, captured, conditions)
        assert not meeting_review._lineage(db, captured, {**conditions, "binding": uid()})
    assert meeting_review.tick()
    prefix = "/v2/courses"
    review = client.get(f"{prefix}/enrollments/{eid}/meetings/{boundary}/review")
    assert review.status_code == 200, review.text
    assert review.json()["submissions"][0]["submissionId"] == submission
    assert client.get(prefix + "/progress").status_code == 200
    records = client.get(prefix + "/records").json()["items"]
    record = next(r for r in records if r["submissionId"] == submission)
    version = record["version"]
    portfolio = post(client, f"/enrollments/{eid}/portfolio",
                     {"submissionId": submission, "decisionRevision": 1, "include": True}, version)
    assert portfolio.status_code == 200, portfolio.text
    appeal = post(client, f"/enrollments/{eid}/appeals", {
        "submissionId": submission, "criterionId": "stop", "decisionRevision": 1,
        "reason": "Проверить границы остановки."}, version)
    assert appeal.status_code == 200, appeal.text
    after = client.get(prefix + f"/enrollments/{eid}/mastery").json()
    assert after["questionId"] == current["questionId"] and after["version"] == current["version"]
    with connect() as db:
        assert work.owner(db, actor, eid, write=False)["state"] == before
