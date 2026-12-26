import json

from services.courses.engine.deeptutor.mastery_gateway import (
    _DIAGNOSTIC_COMMAND,
    diagnostic,
)


def test_diagnostic_only_correlates_uuid_and_allowlisted_fields(monkeypatch, capsys):
    monkeypatch.setenv("COURSES_MASTERY_DIAGNOSTICS", "1")
    command = "12345678-1234-1234-1234-123456789abc"
    token = _DIAGNOSTIC_COMMAND.set(command)
    try:
        diagnostic("gateway_denied", reason="budget_exhausted", content="private text")
    finally:
        _DIAGNOSTIC_COMMAND.reset(token)
    assert json.loads(capsys.readouterr().out) == {
        "mastery_diagnostic": "gateway_denied", "command_id": command, "reason": "budget_exhausted"
    }
    token = _DIAGNOSTIC_COMMAND.set("private text")
    try:
        diagnostic("gateway_denied", reason="private text")
    finally:
        _DIAGNOSTIC_COMMAND.reset(token)
    assert json.loads(capsys.readouterr().out) == {"mastery_diagnostic": "gateway_denied"}
    monkeypatch.delenv("COURSES_MASTERY_DIAGNOSTICS")
    diagnostic("gateway_denied", reason="budget_exhausted")
    assert not capsys.readouterr().out
