import json

import pytest

from scripts.learning_lab import database


@pytest.mark.parametrize("fault", [None, "container", "volume", "shared", "changed"])
def test_dispose_only_new_owned_test_volume(tmp_path, monkeypatch, fault):
    instance = "mastery-author-123-abcdef"
    token = "a" * 32
    cid, vid = "b" * 64, "c" * 64
    name = "learning-pg-" + "d" * 16
    home = tmp_path / instance
    home.mkdir()
    (home / "private.json").write_text(json.dumps({"id": "d" * 64}))
    monkeypatch.setattr(database, "lab_root", lambda: tmp_path)
    calls = []
    stopped = False
    removed = False

    def docker(*args):
        nonlocal stopped, removed
        calls.append(args)
        if args[:2] == ("inspect", name):
            return json.dumps([{
                "Id": cid, "Name": "/" + name,
                "Config": {"Labels": {"persea.test.owner":
                    "wrong" if fault == "container" or (fault == "changed" and stopped) else token,
                    "persea.test.instance": "d" * 64}},
                "Mounts": [{"Type": "volume", "Destination": "/var/lib/postgresql/data", "Name": vid}],
            }])
        if args[:2] == ("volume", "inspect"):
            return json.dumps([{"Name": vid, "Driver": "local", "Scope": "local",
                "Labels": {"persea.test.owner": "wrong" if fault == "volume" else token,
                           "persea.test.instance": "d" * 64}}])
        if args[:2] == ("volume", "ls"):
            return "" if removed else vid
        if args[0] == "ps":
            if removed:
                return ""
            return cid if args[-1].startswith("volume=") and fault != "shared" else (
                "another" if args[-1].startswith("volume=") else cid)
        if args == ("stop", cid):
            stopped = True
            return ""
        if args == ("rm", "-v", cid):
            removed = True
            return ""
        raise AssertionError(args)

    monkeypatch.setattr(database, "docker", docker)
    if fault:
        with pytest.raises(ValueError):
            database.dispose_test_database(instance, token)
        assert not any(c[0] == "rm" for c in calls)
        assert stopped == (fault == "changed")
    else:
        database.dispose_test_database(instance, token)
        assert stopped
        assert ("rm", "-v", cid) in calls


@pytest.mark.parametrize("instance,token", [
    ("demo", "a" * 32), ("mastery-binding-123", "a" * 32),
    ("mastery-binding-123-abcdef", "invalid"),
])
def test_dispose_rejects_non_disposable_instances(instance, token):
    with pytest.raises(ValueError):
        database.dispose_test_database(instance, token)


@pytest.mark.parametrize("fault", [None, "owner", "instance", "shared"])
def test_dispose_orphan_volume_is_scoped_to_one_instance(tmp_path, monkeypatch, fault):
    ident, token, volume = "d" * 64, "a" * 64, "c" * 64
    (tmp_path / "private.json").write_text(json.dumps({"id": ident}))
    removed = []

    def docker(*args):
        if args[0] == "ps":
            if args[-1] == "volume=" + volume and fault == "shared":
                return "b" * 64
            return ""
        if args[:2] == ("volume", "ls"):
            assert args[-1] == "label=persea.test.instance=" + ident
            return "" if removed else volume
        if args[:2] == ("volume", "inspect"):
            assert args[2] == volume
            return json.dumps([{"Name": volume, "Driver": "local", "Scope": "local", "Options": None,
                "Labels": {"persea.test.owner": "wrong" if fault == "owner" else token,
                           "persea.test.instance": "wrong" if fault == "instance" else ident}}])
        if args == ("volume", "rm", volume):
            removed.append(volume)
            return ""
        raise AssertionError(args)

    monkeypatch.setattr(database, "docker", docker)
    if fault:
        with pytest.raises(ValueError):
            database.dispose_owned_lab(tmp_path, token)
        assert not removed
    else:
        database.dispose_owned_lab(tmp_path, token)
        assert removed == [volume]
