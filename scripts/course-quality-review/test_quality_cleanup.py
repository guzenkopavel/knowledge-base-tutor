"""Offline tests for the quality operator's ownership and cleanup boundary."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4, uuid5, NAMESPACE_URL

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "course-pilot"))
import latency_quality_ops as ops


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    base = tmp_path / "quality1"
    base.mkdir(mode=0o700)
    monkeypatch.setattr(ops, "BASE", base)
    logical, owner = str(uuid5(NAMESPACE_URL, "block")), str(uuid4())
    record = dict(block=logical, owner=owner, arm="A")
    marker = base / ("ownership-" + logical + ".json")
    marker.write_text(json.dumps(record))
    marker.chmod(0o600)
    return base, logical, owner, record


class Docker:
    def __init__(self, owner):
        self.owner = owner
        self.calls = []
        self.pg = "a" * 64
        self.hs = "b" * 64
        self.net = "c" * 64
        self.volume = "d" * 64
        self.removed = set()
        self.foreign = False
        self.timeout = False

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        assert kwargs.get("timeout") == 15
        if self.timeout:
            raise subprocess.TimeoutExpired(args, 15)
        kind, verb, *tail = args[1:]
        target = tail[-1]
        if verb == "rm":
            assert target in (self.pg, self.hs, self.net)
            self.removed.add(target)
            if target == self.pg and "--volumes" in tail:
                self.removed.add(self.volume)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        assert verb == "inspect"
        if kind == "volume":
            if target in self.removed:
                return SimpleNamespace(returncode=1, stdout="", stderr="No such volume: " + target)
            data = dict(name=self.volume, created="2026-12-26T00:00:00Z",
                        labels={"com.docker.volume.anonymous": ""}, driver="local", scope="local")
        else:
            identity = {"hs": self.hs, "pg": self.pg, "net": self.net}[target.rsplit("-", 1)[-1]]
            if identity in self.removed:
                return SimpleNamespace(returncode=1, stdout="", stderr="No such " + kind)
            owner = "foreign" if self.foreign else self.owner
            if "{{.Id}}" in tail:
                return SimpleNamespace(returncode=0, stdout=identity, stderr="")
            data = dict(id=identity, labels={"persea.diag": owner})
            if target.endswith("-pg"):
                provision = str(ops.ROOT / "deploy/postgres/provision.sh")
                data.update(name="/" + target, created="2026-12-26T00:00:00Z",
                            image="pgvector/pgvector:pg17", declared={"/var/lib/postgresql/data": {}},
                            binds=[provision + ":/docker-entrypoint-initdb.d/01-provision.sh:ro"],
                            hostMounts=None, volumesFrom=None, mounts=[
                                dict(Type="volume", Name=self.volume, Destination="/var/lib/postgresql/data",
                                     RW=True, Driver="local"),
                                dict(Type="bind", Source=provision,
                                     Destination="/docker-entrypoint-initdb.d/01-provision.sh", RW=False)])
        return SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr="")


@pytest.mark.parametrize("drained", [False, True])
def test_owned_cleanup_by_id_and_volume_policy(runtime, monkeypatch, drained):
    base, logical, owner, record = runtime
    if drained:
        receipt = base / ("drained-" + logical + ".json")
        receipt.write_text(json.dumps(record))
        receipt.chmod(0o600)
    docker = Docker(owner)
    monkeypatch.setattr(ops.subprocess, "run", docker)
    ops.cleanup(logical, "A")
    assert {docker.hs, docker.pg, docker.net} <= docker.removed
    assert (docker.volume in docker.removed) is drained
    assert all(call[-1] in (docker.hs, docker.pg, docker.net)
               for call in docker.calls if "rm" in call)


def test_foreign_owner_never_removed(runtime, monkeypatch):
    _, logical, owner, _ = runtime
    docker = Docker(owner)
    docker.foreign = True
    monkeypatch.setattr(ops.subprocess, "run", docker)
    with pytest.raises(Exception, match="ownership"):
        ops.cleanup(logical, "A")
    assert not docker.removed


def test_timeout_never_removes_unproven_resource(runtime, monkeypatch):
    _, logical, owner, _ = runtime
    docker = Docker(owner)
    docker.timeout = True
    monkeypatch.setattr(ops.subprocess, "run", docker)
    with pytest.raises(subprocess.TimeoutExpired):
        ops.cleanup(logical, "A")
    assert not docker.removed


def test_mismatched_drain_receipt_fails_closed(runtime, monkeypatch):
    base, logical, owner, record = runtime
    receipt = base / ("drained-" + logical + ".json")
    receipt.write_text(json.dumps(dict(record, owner=str(uuid4()))))
    receipt.chmod(0o600)
    docker = Docker(owner)
    monkeypatch.setattr(ops.subprocess, "run", docker)
    with pytest.raises(ValueError, match="Drain receipt"):
        ops.cleanup(logical, "A")
    assert not docker.calls


def test_stopped_checks_real_pid_and_resource_inventory(runtime, monkeypatch):
    base, _, _, _ = runtime
    instance = ops.QualityOps.__new__(ops.QualityOps)
    instance.processes, instance.clusters = [], []
    checks = []
    monkeypatch.setattr(ops, "require_idle", lambda: checks.append("inventory"))
    instance.assert_stopped()
    assert checks == ["inventory"]
    pid = base / "native-D/data/postmaster.pid"
    pid.parent.mkdir(parents=True)
    pid.write_text("123")
    with pytest.raises(ValueError, match="PostgreSQL"):
        instance.assert_stopped()
    assert checks == ["inventory"]


@pytest.mark.parametrize("campaign", ["quality1", "quality2"])
@pytest.mark.parametrize("arm", ["A", "D"])
def test_campaign_arm_resource_names_and_cleanup(tmp_path, monkeypatch, campaign, arm):
    base = tmp_path / campaign
    base.mkdir(mode=0o700)
    monkeypatch.setattr(ops, "BASE", base)
    logical, owner = str(uuid5(NAMESPACE_URL, "block")), str(uuid4())
    marker = base / ("ownership-"+logical+".json")
    marker.write_text(json.dumps(dict(owner=owner, block=logical, arm=arm)))
    marker.chmod(0o600)
    docker = Docker(owner)
    monkeypatch.setattr(ops.subprocess, "run", docker)
    ops.cleanup(logical, arm)
    expected = "persea-latency5-"+campaign+"-"+arm
    inspected = [c[-1] for c in docker.calls if c[1:3] in (["container","inspect"], ["network","inspect"])]
    assert set(inspected) == {expected+"-hs", expected+"-pg", expected+"-net"}
    assert docker.volume not in docker.removed


@pytest.mark.parametrize("campaign", ["quality1", "quality2"])
def test_idle_checks_both_arms_of_selected_campaign(tmp_path, monkeypatch, campaign):
    import socket
    base = tmp_path / campaign
    base.mkdir(mode=0o700)
    monkeypatch.setattr(ops, "BASE", base)
    class Socket:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def bind(self, address): pass
    monkeypatch.setattr(socket, "socket", Socket)
    names = []
    def missing(args, **kwargs):
        names.append(args[-1])
        return SimpleNamespace(returncode=1, stdout="", stderr="No such object")
    monkeypatch.setattr(ops.subprocess, "run", missing)
    ops.require_idle()
    assert set(names) == {"persea-latency5-"+campaign+"-"+arm+"-"+kind
                          for arm in "AD" for kind in ("hs","pg","net")}


@pytest.mark.parametrize("campaign,arm", [("quality3","A"), ("quality2","B"), ("../quality2","D")])
def test_resource_prefix_rejects_unregistered_scope(campaign, arm):
    with pytest.raises(ValueError):
        ops.resource_prefix(arm, campaign)
