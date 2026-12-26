import json

import pytest
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate
from pydantic import ValidationError

from services.courses.contracts import CONTRACTS, Failure
from services.courses.learning import contracts, port
from services.courses.learning.generate import generate


def test_artifacts():
    for name, schema in generate():
        assert json.loads((CONTRACTS / name).read_text()) == schema
        if name.startswith("openapi"):
            validate(schema)
            for path in schema["paths"].values():
                if "post" in path:
                    assert {"409", "422", "503"} <= path["post"]["responses"].keys()
                    assert {"If-Match", "Idempotency-Key", "X-CSRF-Token"} <= {
                        h["name"] for h in path["post"]["parameters"] if h["required"]
                    }
        else:
            Draft202012Validator.check_schema(schema)


def test_public_samples():
    samples = json.loads((CONTRACTS / "examples/learning.v2.json").read_text())
    api = json.loads((CONTRACTS / "openapi.v2.json").read_text())
    for name, sample in samples.items():
        model = getattr(contracts, name)
        assert contracts.checked(model, sample) == sample
        Draft202012Validator({
            "components": api["components"], "$ref": f"#/components/schemas/{name}"
        }).validate(sample)
        with pytest.raises(Failure) as e:
            contracts.checked(model, {**sample, "evaluationRef": "hidden"})
        assert e.value.status == 422
    with pytest.raises(Failure):
        contracts.checked(
            contracts.Submission, {**samples["Submission"], "generation": True}
        )


def test_legacy_appeal_and_versioned_manifests():
    samples = json.loads((CONTRACTS / "examples/learning.v2.json").read_text())
    legacy = {k: v for k, v in samples["Appeal"].items() if k != "clarification"}
    assert contracts.checked(contracts.Appeal, legacy) == samples["Appeal"]
    schema = json.loads((CONTRACTS / "manifest.v2.schema.json").read_text())
    validator = Draft202012Validator(schema)
    for subject in ("physics", "appsec"):
        sample = json.loads((CONTRACTS / f"examples/manifest.v2.{subject}.json").read_text())
        validator.validate(sample)


def test_port_roundtrip():
    binding = {
        "schemaVersion": "2",
        "scope": {"app": "a", "tenant": "t", "subject": "u", "enrollmentId": "e"},
        "generation": 2,
        "stateVersion": 7,
        "editionId": "e1",
    }
    criterion = {"criterionId": "distance", "revision": 1, "assistance": ["hint1"]}
    attempt = {
        "attemptId": "try1",
        "stepId": "measure",
        "variantId": "v",
        "variantRevision": 1,
        "mode": "assessment",
        "workRevision": 3,
        "criteria": [criterion],
    }
    ids = {**binding, "operationId": "op1", "submissionId": "sub1"}
    command = port.Command(
        **ids,
        subjectType="motion.v1",
        attempt=attempt,
        work={"path": "5 m"},
        attachmentIds=[],
        evaluationRef="closed",
    )
    observation = {
        **criterion,
        "part": "path",
        "level": "partial",
        "reason": "units",
        "uncertain": False,
    }
    result = port.Result(
        **ids, state="confirmed", observations=[observation], reason=""
    )
    result.verify(command)
    for change in [
        {"generation": 1},
        {"observations": []},
        {"observations": [{**observation, "assistance": []}]},
        {"observations": [{**observation, "uncertain": True}]},
    ]:
        with pytest.raises(ValueError):
            port.Result(**{**result.model_dump(), **change}).verify(command)
    snapshot = port.Snapshot(
        **binding,
        manifestDigest="a" * 64,
        lastSeq=5,
        materials={"r": 1},
        goals=["distance"],
        lessonOrder=["measure"],
        currentStep="measure",
        stage="answer",
        paused=True,
        method={
            "methodId": "observe",
            "revision": 1,
            "phase": "prompt",
            "remaining": 1,
            "trainingConsent": False,
        },
        attempts=[attempt],
        currentAttempt="try1",
        skipped=[],
        deliveries=[],
        decisions=[],
        due={},
        operations=[],
    )
    for record in (command, result, snapshot):
        assert type(record).model_validate_json(record.model_dump_json()) == record
    assert "closed" not in snapshot.model_dump_json()
    with pytest.raises(ValidationError):
        port.Snapshot(**{**snapshot.model_dump(), "currentAttempt": "lost"})
    with pytest.raises(ValidationError):
        port.Command(**{**command.model_dump(), "subjectType": "request.v1"})
