"""Exercise watchdog termination with a fake Docker CLI. No database is started."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from scripts.learning_lab import pytest_resources

FAKE_DOCKER = '''#!{python}
import json, os, sys
from pathlib import Path
path = Path(os.environ["FAKE_DOCKER_STATE"])
state = json.loads(path.read_text()) if path.exists() else {{}}
args = sys.argv[1:]
container = state.get("container")
volume = state.get("volume")
if args[0] == "ps":
    selector = args[-1]
    if container and (selector == "name=^" + container["Name"] + "$" or
                      selector == "label=persea.test.instance=" + container["Config"]["Labels"]["persea.test.instance"] or
                      selector == "volume=" + volume["Name"]):
        print(container["Id"])
elif args[0] == "inspect":
    assert container and args[1] in (container["Name"][1:], container["Id"])
    print(json.dumps([container]))
elif args[:2] == ["volume", "inspect"]:
    assert volume and args[2] == volume["Name"]
    print(json.dumps([volume]))
elif args[:2] == ["volume", "ls"]:
    if volume:
        print(volume["Name"])
elif args[0] == "stop":
    assert container and args[1] == container["Id"]
elif args[:2] == ["rm", "-v"]:
    assert container and args[2] == container["Id"]
    path.write_text(json.dumps({{"removed": True}}))
else:
    raise RuntimeError(args)
'''

CHILD = '''
import json, os, time
from pathlib import Path
from scripts.learning_lab import database, pytest_resources
pytest_resources.start_watchdog()
def fake_start(instance, *, disposable_token, allow_existing):
    home, state = database.settings(instance)
    name = "learning-pg-" + state["id"][:16]
    volume = "c" * 64
    label = {"persea.test.owner": disposable_token, "persea.test.instance": state["id"]}
    data = {"container": {"Id": "b" * 64, "Name": "/" + name,
              "Config": {"Labels": label}, "Mounts": [{"Type": "volume", "Name": volume,
              "Destination": "/var/lib/postgresql/data"}]},
            "volume": {"Name": volume, "Driver": "local", "Scope": "local",
                       "Options": None, "Labels": label}}
    Path(os.environ["FAKE_DOCKER_STATE"]).write_text(json.dumps(data))
database._start = fake_start
database.start("sample-tests")
print(os.environ[pytest_resources.ROOT_ENV], flush=True)
if os.environ["TEST_EXIT"] in ("kill", "group"):
    time.sleep(60)
else:
    pytest_resources.stop_watchdog()
'''


@pytest.mark.parametrize("termination", ["normal", "kill", "group"])
def test_watchdog_reaps_only_its_registered_resources(tmp_path, termination):
    fake = tmp_path / "docker"
    fake.write_text(FAKE_DOCKER.format(python=sys.executable))
    fake.chmod(0o755)
    state = tmp_path / "state.json"
    env = os.environ.copy()
    for key in (pytest_resources.ROOT_ENV, pytest_resources.TOKEN_ENV):
        env.pop(key, None)
    env.update(PATH=str(tmp_path) + os.pathsep + env["PATH"], FAKE_DOCKER_STATE=str(state),
               TEST_EXIT=termination, LEARNING_LAB_TEST="1")
    child = subprocess.Popen([sys.executable, "-c", CHILD], stdout=subprocess.PIPE,
                             text=True, env=env, cwd=Path(__file__).resolve().parents[2],
                             start_new_session=True)
    root = None
    try:
        root = Path(child.stdout.readline().strip())
        assert root.is_dir() and state.is_file()
        if termination == "kill":
            child.kill()
        elif termination == "group":
            os.killpg(child.pid, signal.SIGTERM)
        child.wait(timeout=30)
        deadline = time.monotonic() + 30
        while root.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not root.exists()
        assert json.loads(state.read_text()) == {"removed": True}
        assert child.returncode == {"normal": 0, "kill": -signal.SIGKILL,
                                    "group": -signal.SIGTERM}[termination]
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stdout.close()
        # A deliberately broken fake Docker must not leave the fake lab root.
        # Never run Docker here or remove a directory without matching the
        # child-created record and the fake state.
        if (root and root.exists() and not root.is_symlink()
            and root.parent.resolve() == Path(tempfile.gettempdir()).resolve()
            and re.fullmatch(r"persea-pytest-[a-z0-9_]+", root.name)
            and root.stat().st_uid == os.getuid()):
            token = (root / ".owner").read_text()
            record = json.loads((root / ".records/sample-tests-v2.json").read_text())
            identity = json.loads((root / "sample-tests-v2/private.json").read_text())["id"]
            fake_state = json.loads(state.read_text())
            container = fake_state.get("container", {})
            if (record == {"instance": "sample-tests-v2", "token": token}
                and (fake_state.get("removed") is True or (
                    container.get("Name") == "/learning-pg-" + identity[:16]
                    and container.get("Config", {}).get("Labels", {}).get("persea.test.owner") == token))):
                shutil.rmtree(root)


def test_cleanup_continues_after_failure_and_preserves_registry(tmp_path, monkeypatch):
    from scripts.learning_lab import database

    (tmp_path / ".records").mkdir()
    for name in ("first-tests", "second-tests"):
        (tmp_path / name).mkdir()
        (tmp_path / ".records" / (name + ".json")).write_text(json.dumps(
            {"instance": name, "token": "a" * 64}))
    visited = []

    def dispose(home, token):
        visited.append(home.name)
        if home.name == "first-tests":
            raise ValueError("ownership mismatch")

    monkeypatch.setattr(pytest_resources, "active_root", lambda: tmp_path)
    monkeypatch.setattr(database, "dispose_owned_lab", dispose)
    with pytest.raises(RuntimeError, match="private registry retained"):
        pytest_resources.cleanup()
    assert visited == ["first-tests", "second-tests"]
    assert tmp_path.exists()
