"""Exercise shared ingress routing and TTS negotiation without a database."""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.courses.interaction import voice
from services.courses.learning import voice_mastery


def test_voice_routes_and_tts_negotiation(monkeypatch):
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic")
    app = FastAPI()
    app.add_api_route("/v1", voice.ingress, methods=["POST"])
    app.add_api_route("/v2", voice.ingress_v2, methods=["POST"])
    connection = object()
    app.state.media = SimpleNamespace(connection=connection)
    app.state.learning_voice = lambda event: {"route": "learning"}
    monkeypatch.setattr(voice_mastery, "receive", lambda event: {"route": "mastery"})

    def receive(event, acquire, negotiate):
        return {"media": acquire is connection, "negotiate": negotiate}

    monkeypatch.setattr(voice, "receive", receive)
    headers = {"Authorization": "Bearer synthetic", "X-Course-TTS": "1"}
    v2 = {
        "type": "course.v2.speak",
        "callId": "call",
        "generation": 1,
        "scopeRev": "scope",
        "deliveryId": "delivery",
        "contentRev": "content",
        "requestId": "request",
        "playbackId": "playback",
        "seq": 1,
    }
    v1 = {
        "type": "course.v1.speak",
        "callId": "call",
        "generation": 1,
        "scopeRev": "scope",
        "deliveryId": "delivery",
        "turnId": "turn",
        "inputRev": 1,
        "seq": 1,
    }
    with TestClient(app) as client:
        assert client.post("/v1", headers=headers, json=v1).json() == {
            "media": False, "negotiate": False
        }
        assert client.post("/v2", headers=headers, json=v2).json() == {
            "media": True, "negotiate": True
        }
        assert client.post("/v2", headers={"Authorization": "Bearer synthetic"}, json=v2).json() == {
            "media": True, "negotiate": False
        }
        for endpoint, protocol, call_id, route in (
            ("/v1", "course.v1", "learning-test", "learning"),
            ("/v2", "course.v2", "mastery-test", "mastery"),
            ("/v2", "course.v2", "intent-test", "mastery"),
        ):
            event = {"type": protocol + ".open", "callId": call_id, "ticket": "ticket"}
            assert client.post(endpoint, headers=headers, json=event).json() == {"route": route}
