import json

import pytest

from scripts.learning_lab import database


def test_existing_only_never_creates_a_lab_or_container(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "lab_root", lambda: tmp_path)
    monkeypatch.setenv("LEARNING_LAB_REQUIRE_EXISTING", "1")
    monkeypatch.delenv("LEARNING_LAB_TEST", raising=False)
    monkeypatch.delenv("PERSEA_PYTEST_LAB_ROOT", raising=False)
    monkeypatch.delenv("PERSEA_PYTEST_LAB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="Existing lab state"):
        database.start("demo")
    assert not (tmp_path / "demo").exists()
    home = tmp_path / "demo"
    home.mkdir()
    state = {key: "a" * 64 for key in ("id", "postgres", "a", "b", *database.OWNERS.values())}
    path = home / "private.json"
    path.write_text(json.dumps(state))
    original = path.read_bytes()
    calls = []

    def docker(*args, **kwargs):
        calls.append(args)
        assert args[0] == "ps"
        return ""

    monkeypatch.setattr(database, "docker", docker)
    with pytest.raises(ValueError, match="Existing lab container"):
        database.start("demo")
    assert calls and path.read_bytes() == original
