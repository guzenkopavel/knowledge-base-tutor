"""A first spoken request has no model cost until explicit confirmation."""
# ruff: noqa: F811
import os

import pytest

from services.courses.contracts import Failure
from services.courses.learning import voice_mastery as voice
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import lab, lab_database  # noqa: F401


def test_first_voice_request_is_scoped_and_confirmed_once(lab, monkeypatch):
    client, edition, _ = lab
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-voice-secret-" + "x" * 40)
    request = {"course": "physics-intro", "origin": {"kind": "template", "editionId": edition}}

    def post(path, data, version, key=None):
        return client.post("/v2/courses" + path, json=data,
            headers={"if-match": f'"{version}"', "idempotency-key": key or uid()})

    key = uid()
    created = post("/intents/voice-init", request, 0, key)
    assert created.status_code == 200, created.text
    assert post("/intents/voice-init", request, 0, key).json() == created.json()
    ident = created.json()["resourceId"]
    path = "/intents/" + ident
    assert client.get("/v2/courses" + path).json()["status"] == "draft"
    assert post(path + "/previews", {}, 1).status_code == 409
    with connect() as db:
        assert db.execute("SELECT count(*) FROM learning_intent_jobs WHERE intent=%s", (ident,)).fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM learning_intent_selections WHERE intent=%s", (ident,)).fetchone()[0] == 0
    grant = post(path + "/voice-call", {"consent": True}, 1)
    assert grant.status_code == 200, grant.text
    g = grant.json()
    url = "/internal/course-v2/turn-events"
    headers = {"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]}
    opened = client.post(url, headers=headers, json={"type": "course.v2.open", "callId": g["callId"], "ticket": g["ticket"]})
    assert opened.status_code == 200, opened.text
    lease = opened.json()
    base = {"callId": g["callId"], "scopeRev": lease["scopeRev"], "generation": lease["generation"],
            "deliveryId": lease["deliveryId"], "turnId": uid()}
    for kind, seq, rev, extra in [("start", 1, 0, {}), ("final", 2, 1, {
            "text": "Хочу разобраться в движении.", "author": "verified", "end": "complete"})]:
        result = client.post(url, headers=headers, json={**base, "type": "course.v2." + kind,
                             "seq": seq, "inputRev": rev, **extra})
        assert result.status_code == 200, result.text
    draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
    assert draft["text"] == "Хочу разобраться в движении."
    assert post(path + "/turns", {"text": draft["text"]}, 1).status_code == 409
    body = {"text": draft["text"], "source": "voice_transcript", "transcriptId": draft["id"],
            "confirmUnchanged": True}
    key = uid()
    confirmed = post(path + "/turns", body, 1, key)
    assert confirmed.status_code == 200, confirmed.text
    assert post(path + "/turns", body, 1, key).json() == confirmed.json()
    assert post(path + "/turns", body, 1).status_code == 409
    with pytest.raises(Failure):
        voice.receive({**base, "type": "course.v2.start", "seq": 3, "inputRev": 0})
    with connect() as db:
        assert db.execute("SELECT count(*) FROM learning_intent_jobs WHERE intent=%s", (ident,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s", (draft["id"],)).fetchone()[0] == 1
