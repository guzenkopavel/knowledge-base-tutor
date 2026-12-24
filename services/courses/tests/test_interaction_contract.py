import json

from jsonschema import Draft202012Validator
from pytest import raises

from services.courses.contracts import CONTRACTS, Failure, check


def test_web_examples_and_rejections():
    examples = json.loads((CONTRACTS / "examples/lesson/requests.json").read_text())
    for name, data in examples.items():
        check(name, data)
        with raises(Failure):
            check(name, {**data, "subjectId": "override"})
    with raises(Failure):
        check("ModeChange", {"mode": "guess"})


def test_voice_ingress():
    schema = json.loads(
        (CONTRACTS.parent / "voice-protocol/course-v1.schema.json").read_text()
    )
    validate = Draft202012Validator(schema).is_valid
    event = {
        "callId": "c7",
        "turnId": "t9",
        "generation": 2,
        "deliveryId": "d4",
        "scopeRev": "r6",
        "seq": 1,
        "inputRev": 0,
    }
    assert validate(dict(event, type="course.v1.start"))
    final = dict(
        event,
        type="course.v1.final",
        inputRev=3,
        seq=8,
        text="Tea",
        author="verified",
        end="complete",
    )
    assert validate(final)
    assert not validate(dict(final, mode="auto"))
    assert not validate(dict(final, author="client"))
