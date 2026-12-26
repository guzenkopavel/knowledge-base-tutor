"""Fail-closed checks for unavailable handoff components."""

import subprocess

import pytest

from services.courses.engine.deeptutor.mastery import MasteryRejected, _pin
from services.courses.learning.portable_mastery import PortableProvider


def test_missing_and_old_native_component_are_not_used(tmp_path, monkeypatch):
    monkeypatch.setenv("COURSES_DEEPTUTOR_ROOT", str(tmp_path))
    with pytest.raises(RuntimeError, match="deeptutor_installation_unavailable"):
        _pin()
    source = tmp_path / "src"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    subprocess.run(
        ["git", "-C", str(source), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "-q", "--allow-empty", "-m", "old revision"],
        check=True,
    )
    with pytest.raises(RuntimeError, match="deeptutor_revision_mismatch"):
        _pin()


def test_incomplete_portable_snapshot_is_rejected_before_storage(tmp_path):
    provider = PortableProvider(tmp_path, guard=None, manifest={})
    with pytest.raises(MasteryRejected, match="invalid_portable_state"):
        provider.import_state("binding", {}, {"schema": "mastery-transfer.v1"}, command_id="test")
    assert not (tmp_path / ".portable").exists()
