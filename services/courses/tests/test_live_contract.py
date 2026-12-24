import pytest

from services.courses.contracts import Failure, check
from services.courses.interaction.voice import schema, schema_v2


def test_live_http():
    call = {"lessonId": "cafe", "generation": 2, "modeRev": 4, "scopeRev": "s"}
    check("LessonCall", call)
    check("LiveCall", dict(call, protocol="course.v2"))
    with pytest.raises(Failure):
        check("LiveCall", dict(call, protocol="course.v1"))
    with pytest.raises(Failure):
        check("LessonCall", dict(call, protocol="course.v2"))
    body = {
        "attemptId": "a",
        "operationId": "o",
        "generation": 2,
        "scopeRev": "s",
        "locale": "ru",
    }
    check("FeedbackRequest", body)
    for patch in ({"text": "x"}, {"subjectId": "x"}, {"locale": "xx"}):
        with pytest.raises(Failure):
            check("FeedbackRequest", {**body, **patch})


def test_typed_ingress():
    event = {
        "type": "course.v2.speak",
        "callId": "c",
        "generation": 2,
        "scopeRev": "s",
        "deliveryId": "d",
        "seq": 1,
        "requestId": "r",
        "playbackId": "p",
        "contentRev": "h",
    }
    assert schema_v2.is_valid(event)
    assert not schema.is_valid(event)
    for patch in ({"turnId": "t"}, {"text": "x"}, {"seq": 0}, {"requestId": ""}):
        assert not schema_v2.is_valid({**event, **patch})
    assert not schema_v2.is_valid(
        {"type": "course.v1.open", "callId": "old", "ticket": "t"}
    )
