"""Lesson-space HTTP uses the authorized current task and submits one frozen work."""
# ruff: noqa: F811
import os
from copy import deepcopy
from typing import ClassVar

from fastapi.testclient import TestClient

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.engine.deeptutor import mastery as native
from services.courses.learning import mastery
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import Native, Study, library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import post


def test_current_resource_and_frozen_http_submission(library_lab, monkeypatch):
    class Provider(Native):
        maps: ClassVar[dict] = {}

        def create(self, binding, topic):
            result = Study.create(self, binding, topic)
            self.maps[binding] = result["state"]
            return result

        def turn(self, binding, **kwargs):
            state = deepcopy(self.maps[binding])
            state.update(active_module_id="measure", pending_question={
                "question_id": "next" if kwargs.get("mastery_answer") else "first",
                "prompt": "Как найти путь?", "questions": []})
            if kwargs.get("mastery_answer"):
                state["attempts"] = [{"question_id": "first"}]
            text = programs.variants()["F1-ruler"]["text"]
            return {"status": "waiting_input", "state": state, "events": [
                {"event_id": "event", "cursor": 1, "type": "content",
                 "data": {"text": text, "turn_id": "turn"}}]}

    monkeypatch.setattr(native, "MasteryAdapter", Provider)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]
    m = programs.mastery_programs()["physics-intro"]
    enrolled = post(client, "/enrollments", {"editionId": library_lab,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*m["requiredCapabilities"], "mastery.v1"]})
    assert enrolled.status_code == 200, enrolled.text
    eid = enrolled.json()["resourceId"]
    assert mastery.tick() and mastery.tick()
    path = f"/enrollments/{eid}/mastery"
    state = client.get("/v2/courses" + path).json()
    assert len(state["lessonResources"]) == 1
    resource = state["lessonResources"][0]
    opened = post(client, path + "/lesson-spaces", {
        "resourceId": resource["id"], "resourceVersion": resource["version"],
        "capabilities": {"motion": True}}, state["version"])
    assert opened.status_code == 200, opened.text
    sid = opened.json()["resourceId"]
    space = path + "/lesson-spaces/" + sid
    view = client.get("/v2/courses" + space).json()
    assert view["kind"] == "ruler"
    changed = post(client, space + "/change", {"operation": {"type": "seek", "time": 2}},
                   view["revision"])
    assert changed.status_code == 200, changed.text
    view = client.get("/v2/courses" + space).json()
    saved = post(client, space + "/work", {"work": {
        "entries": {"answer": "Путь равен 10 м"}, "selections": []}}, view["revision"])
    assert saved.status_code == 200, saved.text
    view = client.get("/v2/courses" + space).json()
    body = {"workRevision": view["workRevision"], "generation": state["generation"],
            "actionId": state["actionId"], "questionId": state["questionId"], "baseRevision": 0}
    key = uid()
    submitted = post(client, space + "/submit", body, view["revision"], key)
    assert submitted.status_code == 200, submitted.text
    assert post(client, space + "/submit", body, view["revision"], key).json() == submitted.json()
    assert mastery.tick()
    with connect() as db:
        assert db.execute("SELECT count(*) FROM learning_submissions s JOIN learning_attempts a "
                          "ON a.id=s.attempt WHERE a.enrollment=%s", (eid,)).fetchone()[0] == 1
