"""Mixed release checks. Historical code runs from a temporary Git archive."""

# ruff: noqa: F811
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.learning_lab.fixtures import lab_actors
from services.courses.learning import mastery
from services.courses.storage import connect
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def historical(tmp_path):
    archive = subprocess.run(
        [
            "git",
            "archive",
            "a685864",
            "services/courses",
            "services/common",
            "packages/courses-contracts",
            "packages/voice-protocol",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        tree.extractall(tmp_path, filter="data")
    return tmp_path


def old_python(directory, code):
    env = dict(
        os.environ,
        PYTHONPATH=str(directory),
        COURSES_ORIGIN="http://127.0.0.1:18888",
        COURSES_PILOT="1",
        COURSES_LEARNING="1",
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return json.loads(result.stdout.splitlines()[-1])


def test_historical_courses_does_not_advertise_learning_v2(historical, monkeypatch):
    from services.courses.http.app import create_app

    monkeypatch.setenv("COURSES_ORIGIN", "http://127.0.0.1:18888")
    monkeypatch.setenv("COURSES_PILOT", "1")
    monkeypatch.setenv("COURSES_LEARNING", "1")
    old = old_python(
        historical,
        """
import json
from fastapi.testclient import TestClient
from services.courses.http.app import create_app
client = TestClient(create_app(), base_url='http://127.0.0.1:18888')
print(json.dumps([client.get('/v2/courses/capabilities').status_code,
    client.options('/v1/courses/session').status_code]))
""",
    )
    paths = {route.path for route in create_app().routes}
    assert old[0] == 404
    assert old[1] == 405
    assert "/v2/courses/capabilities" in paths
    assert "/v1/courses/session" in paths


def test_disabled_provider_keeps_open_work_and_does_not_dispatch(
    lab, historical, monkeypatch
):
    client, edition, manifest = lab
    # The historical lesson client uses the v1 session endpoint.
    assert client.get("/v1/courses/session").status_code == 200
    assert client.get("/v2/courses/capabilities").status_code == 200
    response = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    provider = Provider()
    assert mastery.tick(provider=provider)
    assert mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"

    def view():
        result = client.get("/v2/courses" + path)
        assert result.status_code == 200, result.text
        return result.json()

    before = view()
    assert before["questionId"] and before["parts"]
    draft = {
        "generation": before["generation"],
        "actionId": before["actionId"],
        "questionId": before["questionId"],
        "baseRevision": 0,
        "text": "Черновик",
        "answers": {},
    }
    assert post(client, path + "/draft", draft, before["version"]).status_code == 200
    current = view()
    answer = {
        **draft,
        "baseRevision": current["draft"]["revision"],
        "purpose": "answer",
    }
    response = post(client, path + "/turn", answer, current["version"])
    assert response.status_code == 200, response.text
    monkeypatch.setenv("COURSES_DEEPTUTOR_ENABLED", "0")
    assert view()["questionId"] == before["questionId"]
    assert view()["draft"]["text"] == "Черновик"
    assert post(client, path + "/turn", answer, view()["version"]).status_code == 409
    with connect() as db:
        queued = db.execute(
            """SELECT id FROM learning_mastery_commands
            WHERE binding=(SELECT id FROM learning_mastery_bindings WHERE enrollment=%s)
            AND status='queued'""",
            (eid,),
        ).fetchone()[0]
        assert mastery.claim(db) is None
    # An old A1 worker sees no v2 work even with the new database schema.
    assert (
        old_python(
            historical,
            """
import json
from services.courses.worker import claim
print(json.dumps(claim() is None))
""",
        )
        is True
    )
    calls = len(provider.calls)
    monkeypatch.delenv("COURSES_DEEPTUTOR_ENABLED")
    with connect() as db:
        job = mastery.claim(db)
    assert job["id"] == queued
    assert mastery.run(job, provider=provider)
    assert [call[0] for call in provider.calls[calls:]] == ["turn"]
    with connect() as db:
        assert mastery.claim(db) is None
