import copy
import json
import pytest
import latency_quality_run as r

T = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
RUN = "00000000-0000-0000-0000-000000000001"


def plan():
    return r.register(RUN, dict(spent=0, counts={}), T, {"fixture": "hash"})


def test_registration_coverage_and_limits():
    p = plan()
    r.verify(p, {"fixture": "hash"})
    assert len(p["actions"]) == 244
    assert len({a["slot"] for a in p["actions"]}) == 244
    subjects = [s for a in p["actions"] for s in a["subjects"]]
    assert len(subjects) == len(set(subjects))
    assert len({b["sha"] for b in p["blocks"]}) == len(p["blocks"])
    assert [i for b in p["blocks"] for i in b["actions"]] == list(range(244))
    for b in p["blocks"]:
        assert b["bound"] <= 10000000
        upper, bound = r.admit(p, p["baseline"], [p["actions"][i] for i in b["actions"]])
        assert upper == b["upper"] and bound == b["bound"]
    assert sum(b["bound"] for b in p["blocks"]) > p["total"]
    with pytest.raises(ValueError):
        r.verify(p, {"fixture": "changed"})
    tampered = copy.deepcopy(p)
    tampered["actions"][0]["upper"]["memory"] += 1
    with pytest.raises(ValueError):
        r.verify(tampered, {"fixture": "hash"})


def test_budget_rejects_before_launch():
    p = plan()
    a = p["actions"][0]
    with pytest.raises(ValueError):
        r.admit(p, dict(spent=10000000, counts={}), [a])
    with pytest.raises(ValueError):
        r.admit(p, dict(spent=0, counts={"unexpected": 1}), [a])


def test_env_binds_two_subjects_and_engine():
    p = plan()
    a = next(a for a in p["actions"] if len(a["subjects"]) == 2)
    env = r.browser_env(a, {"OPENROUTER_API_KEY": "secret", "PATH": "/bin"}, {})
    assert "OPENROUTER_API_KEY" not in env
    assert json.loads(env["PILOT_QUALITY_SUBJECTS"]) == a["subjects"]
    assert [env["PILOT_SLOT_1"], env["PILOT_SLOT_2"]] == a["voices"]
    assert env["COURSES_ENGINE"] == a["metadata"]["engine"]
    with pytest.raises(ValueError):
        r.browser_env(p["actions"][0], {}, {})


def test_long_requires_both_independent_results():
    a = next(a for a in plan()["actions"] if a["metadata"]["action"] == "long")
    m = a["metadata"]
    common = dict(version=m["version"], engine=m["engine"], mode=m["mode"],
                  lesson=m["lesson"], profile=m["profile"])
    raw = dict(common, rows=[dict(common, check="long:" + m["case"][:2] + "-" + str(i),
                                    kind="voice", outcome="open") for i in (1, 2)])
    assert len(r.decode(a, raw)) == 2
    raw["rows"].pop()
    with pytest.raises(ValueError):
        r.decode(a, raw)


class Fake:
    def __init__(self, p, fail=False):
        self.p, self.fail, self.events = p, fail, []
    def source_hashes(self): return {"fixture": "hash"}
    def lock(self):
        from contextlib import nullcontext
        return nullcontext()
    def verify_seal(self, p): self.events.append("seal")
    def reconciled_snapshot(self, p, b): return p["baseline"]
    def claim_block(self, b): self.events.append("claim-block")
    def start(self, *a): self.events.append("start")
    def claim(self, slot): self.events.append("claim")
    def run(self, a):
        if self.fail: raise RuntimeError("uncertain")
        m = a["metadata"]
        return dict(version=m["version"], engine=m["engine"], mode=m["mode"], lesson=m["lesson"],
                    profile=m.get("profile", "L"), rows=[dict(version=m["version"], engine=m["engine"],
                    mode=m["mode"], lesson=m["lesson"], profile=m.get("profile", "L"), kind="draft",
                    check="draft", outcome="pass", text=True, source=True, edited=True, single=True)])
    def record(self, *a): self.events.append("record")
    def drain(self, *, incomplete=False): self.events.append("drain-incomplete" if incomplete else "drain")
    def stop(self): self.events.append("stop")
    def assert_stopped(self): pass
    def reconcile(self): self.events.append("reconcile")
    def finish(self, *a): self.events.append("finish")
    def quarantine(self, *a): self.events.append("quarantine")


def test_failure_stops_and_quarantines_without_retry():
    p = plan()
    b = next(b for b in p["blocks"] if p["actions"][b["actions"][0]]["metadata"]["action"] == "draft")
    ops = Fake(p, fail=True)
    with pytest.raises(RuntimeError):
        r.execute_block(p, b["sha"], ops)
    assert ops.events == ["seal", "claim-block", "start", "claim", "drain-incomplete", "stop", "reconcile", "quarantine"]


def test_success_only_once_per_action():
    p = plan()
    b = next(b for b in p["blocks"] if p["actions"][b["actions"][0]]["metadata"]["action"] == "draft")
    ops = Fake(p)
    rows = r.execute_block(p, b["sha"], ops)
    assert len(rows) == len(b["actions"])
    assert ops.events[-3:] == ["stop", "reconcile", "finish"]


def test_matrix_requires_exact_observed_routes_and_engine(monkeypatch):
    import xml.etree.ElementTree as ET
    import latency_quality as q
    from pathlib import Path
    repo = Path.cwd()
    for key in ("FIXTURE", "SOURCE"):
        monkeypatch.setattr(q, key, repo / getattr(q, key).relative_to(q.ROOT))
    monkeypatch.setattr(q, "ROOT", repo)
    monkeypatch.setattr(q, "ROUTES_FILE", repo/"services/courses/tests/test_cases.py")
    root = ET.Element("testsuite")
    for mode in q.MODES:
        for route in q.routes():
            test = ET.SubElement(root, "testcase", name=f"test_voice_matrix[{route[0]}-{mode}]")
            ET.SubElement(test, "system-out").text = "\n".join(
                f"deeptutor {mode == 'auto'} {name} receipt 0.1 verdict 0.2" for name in route)
    xml = ET.tostring(root, encoding="unicode")
    rows = q.matrix_rows(xml, "deeptutor", "D")
    assert len(rows) == 22 and all(q.valid_grade(r) for r in rows)
    assert not q.matrix_rows(xml.replace("deeptutor", "reference", 1), "deeptutor", "D")
    assert not q.matrix_rows(xml.replace("</testsuite>", "<testcase><failure/></testcase></testsuite>"), "deeptutor", "D")


@pytest.mark.parametrize("engine", ["reference", "deeptutor"])
@pytest.mark.parametrize("arm", ["A", "D"])
def test_runtime_guard_exact_binding(tmp_path, monkeypatch, engine, arm):
    import hashlib
    import latency_quality_guard as g
    base = tmp_path / "quality1"
    base.mkdir(mode=0o700)
    for folder in ("memory", "native-"+arm):
        (base/folder).mkdir(mode=0o700)
    def write(path, value):
        path.write_text(value)
        path.chmod(0o600)
    p = plan()
    a = next(a for a in p["actions"] if a["metadata"]["version"] == arm
             and a["metadata"]["engine"] == engine and a["metadata"]["action"] == "draft")
    block = next(b for b in p["blocks"] if a["index"] in b["actions"])
    write(base/"plan.json", json.dumps(p))
    write(base/"seal.json", json.dumps(dict(sources=p["sourceHashes"],
          files={"plan.json": hashlib.sha256((base/"plan.json").read_bytes()).hexdigest()})))
    write(base/("block-"+block["sha"]+".start"), "started")
    write(base/("action-"+a["slot"]+".start"), "started")
    dsn = f"postgresql://companion_courses:synthetic@127.0.0.1:{'197' if arm == 'A' else '199'}49/companion_courses"
    config = base/"memory"/("client-A.json" if arm == "A" else "client.json")
    write(config, json.dumps({"a":dict(tenant="demo",memory="http://127.0.0.1:"+("19742" if arm=="A" else "19942"),
                                    agent="http://127.0.0.1:19944",operator="http://127.0.0.1:19945")}))
    monkeypatch.setattr("latency_block.load_env", lambda path: {"COURSES_DSN":dsn})
    env = r.browser_env(a, {}, {})
    env.update(COURSES_TTS_DIRECTORY=str(base), COURSES_COMPANION_CONFIG=str(config),
               COURSES_DSN=dsn, COURSES_ORIGIN="http://127.0.0.1:"+("19750" if arm=="A" else "19950"),
               PILOT_QUALITY_ACTION=a["slot"], COURSES_QUALITY_ENGINE=engine)
    assert g.verify_live_env(engine, env, base) == a
    for field, value in (("COURSES_ENGINE", "other"), ("PILOT_QUALITY_ACTION", "unknown"),
                         ("PILOT_SLOT_1", "wrong"), ("COURSES_DSN", dsn+"?other=1"),
                         ("COURSES_QUALITY_MODEL_CAPS", "{}"), ("PILOT_SLOT_9", "extra")):
        with pytest.raises(ValueError):
            g.verify_live_env(engine, dict(env, **{field:value}), base)
    marker = base/("action-"+a["slot"]+".start")
    marker.unlink()
    marker.symlink_to(base/"plan.json")
    with pytest.raises(ValueError):
        g.verify_live_env(engine, env, base)


def test_real_lifecycle_rejects_crash_and_allows_zero_dispatch(tmp_path, monkeypatch):
    import latency_quality_ops as o
    import latency_dialogue_run as d
    base = tmp_path/"quality1"
    (base/"blocks").mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(o, "BASE", base)
    p = plan()
    p["baseline"] = dict(last=0, through=0, spent=0, counts={k:0 for k in r.ROUTES})
    monkeypatch.setattr(d, "billing_check", lambda *args:p["baseline"])
    monkeypatch.setattr(d, "require_reconciled", lambda *args:None)
    monkeypatch.setattr(o, "ledger", lambda:p["baseline"])
    monkeypatch.setattr(o.Ops, "reconcile", lambda *args:pytest.fail("No billing request expected"))
    ops = o.QualityOps(p, tmp_path/"router", {}, "unused")
    ops.billing_run = RUN
    first, second = p["blocks"][:2]
    assert ops.reconciled_snapshot(p, first) == p["baseline"]
    ops.reconcile()
    ops.claim_block(first)
    with pytest.raises(ValueError):
        ops.reconciled_snapshot(p, second)
    # Complete the first zero-dispatch block using the actual claim and
    # evidence writers, then check the next admission and corruption paths.
    rows = []
    for i in first["actions"]:
        slot = p["actions"][i]["slot"]
        ops.claim(slot)
        ops.record(slot, [])
    monkeypatch.setattr(d, "billing_check", lambda *args:p["baseline"])
    monkeypatch.setattr("latency_compare.ledger_rows", lambda *args:[])
    ops.finish(first, rows, p["baseline"])
    assert ops.reconciled_snapshot(p, second) == p["baseline"]
    evidence = base/"blocks"/("action-"+p["actions"][first["actions"][0]]["slot"]+".json")
    evidence.write_text('{"rows":[{"changed":true}]}')
    with pytest.raises(ValueError, match="Changed completion"):
        ops.reconciled_snapshot(p, second)


@pytest.mark.parametrize("order", [("A","D"), ("D","A")])
def test_real_start_stop_reuses_base_without_cross_arm_configuration(tmp_path, monkeypatch, order):
    import json
    import latency_quality_ops as o
    import latency_diag
    import latency_block
    import latency_native_memory as native
    base, old = tmp_path/"quality1", tmp_path/"old"
    for d in (base/"memory", base/"native-pg", old):
        d.mkdir(parents=True, mode=0o700)
    (base/"native-pg/credentials.json").write_text(json.dumps(
        {"memory":"synthetic-memory","user-profile":"synthetic-profile"}))
    (base/"memory/password").write_text("synthetic")
    (base/"trace-salt").write_text("synthetic")
    tariffs = {r:22000 for r in ("tutor","grader","memory")} | {"G":120000,"X":15360,"F":0}
    previous = dict(total=10000000, profiles={
        "G":dict(perRequest=120000), "X":dict(perRequest=15360, tariff="dec24-xai-15", maxBytes=1024),
        "F":dict(perRequest=0)}, tutor=dict(perRequest=22000), grader=dict(perRequest=22000),
        memory=dict(perRequest=22000))
    (old/"pilot.json").write_text(json.dumps(previous))
    monkeypatch.setattr(o, "BASE", base)
    monkeypatch.setattr(o, "OLD", old)
    from latency_voice_ops import policy
    monkeypatch.setattr(o, "policy", lambda old, snap, upper: policy(
        old, snap, upper, nominal={k:0 for k in r.ROUTES}))
    monkeypatch.setattr(latency_diag, "cluster", lambda *args:None)
    monkeypatch.setattr(latency_block, "wait_http", lambda *args:None)
    removed = []
    monkeypatch.setattr(o, "cleanup", lambda owner,arm:removed.append((owner,arm)))
    monkeypatch.setattr(o, "require_idle", lambda:None)
    p = r.register(RUN, dict(last=0, through=0, spent=0, counts={k:0 for k in r.ROUTES}), tariffs, {})
    ops = o.QualityOps(p, tmp_path/"router", {}, "unused")
    calls = []
    class Process:
        def poll(self): return 0
    def launch(args, env, cwd):
        calls.append((list(args), env.get("COURSES_DIALOGUE_CAMPAIGN"), str(cwd)))
        if any(str(a).endswith("latency_memory.py") for a in args):
            arm = env["COURSES_DIALOGUE_CAMPAIGN"][-1]
            cfg = {"a":dict(tenant="demo", memory="http://127.0.0.1:19942",
                             agent="http://127.0.0.1:19944", operator="http://127.0.0.1:19945")}
            target=base/"memory/client.json"
            assert not target.exists()
            target.write_text(json.dumps(cfg))
            target.chmod(0o600)
        proc=Process()
        ops.processes.append(proc)
        return proc
    monkeypatch.setattr(ops, "_launch", launch)
    original = native.HOME, native.PORT
    try:
        seen=set()
        for arm in order:
            b=next(b for b in p["blocks"] if b["group"] == [arm,"reference"])
            subjects={s for i in b["actions"] for s in p["actions"][i]["subjects"]}
            assert not subjects & seen
            seen |= subjects
            ops.block=b
            ops.start(arm,"reference",b,p["baseline"])
            assert ops.current == dict(arm=arm, engine="reference")
            assert native.HOME == base/"native-pg"
            assert json.loads((base/"memory/client-A.json").read_text())["a"]["memory"].endswith("19742")
            assert json.loads((base/"memory/client.json").read_text())["a"]["memory"].endswith("19942")
            ops.stop()
            assert (native.HOME,native.PORT)==original
        assert [x[1] for x in calls if any(str(a).endswith("latency_memory.py") for a in x[0])] == ["quality1-"+a for a in order]
        from uuid import UUID, uuid5
        assert removed == [(str(uuid5(UUID(RUN), next(b["sha"] for b in p["blocks"]
                           if b["group"] == [a,"reference"]))),a) for a in order]
        assert len(list((base/"memory").glob("client-previous-*.json"))) == 1
        # A stale binding from a previous arm must not silently be reused.
        (base/"memory/client-A.json").write_text('{"a": {"memory": "foreign"}}')
        other=next(b for b in p["blocks"] if b["group"] == ["D","deeptutor"])
        ops.block=other
        with pytest.raises(ValueError, match="Companion binding changed"):
            ops.start("D","deeptutor",other,p["baseline"])
        ops.stop()
    finally:
        native.HOME,native.PORT=original


def test_cleanup_refuses_foreign_resources(monkeypatch):
    import latency_quality_ops as o
    class Result:
        returncode=0
        stdout="foreign"
        stderr=""
    calls=[]
    def run(args, **kwargs):
        calls.append(args)
        return Result()
    monkeypatch.setattr(o.subprocess, "run", run)
    with pytest.raises(ValueError, match="Foreign"):
        o.cleanup(RUN, "A")
    assert len(calls)==1 and calls[0][1:3]==["container","inspect"]


def test_real_seal_rejects_changed_web_ledger_and_plan(tmp_path, monkeypatch):
    import hashlib
    import latency_quality_ops as o
    import latency_block
    base, old = tmp_path/"quality1", tmp_path/"old"
    for d in (base, old):
        d.mkdir(mode=0o700)
    monkeypatch.setattr(o, "BASE", base)
    monkeypatch.setattr(o, "OLD", old)
    monkeypatch.setattr(o, "sources", lambda:{})
    monkeypatch.setattr(o, "nominal_usage", lambda snapshot:{k:0 for k in r.ROUTES})
    monkeypatch.setattr(latency_block, "tree_hash",
                        lambda root, names:hashlib.sha256((root/"web-data").read_bytes()).hexdigest())
    def write(p, data):
        p.write_bytes(data)
        p.chmod(0o600)
    write(old/"cost.sqlite", b"synthetic-ledger")
    write(old/"start-usage", b"synthetic-opening")
    (base/"cost.sqlite").symlink_to(old/"cost.sqlite")
    write(base/"web-data", b"web")
    p = plan()
    p = r.register(RUN, p["baseline"], T, {})
    write(base/"plan.json", json.dumps(p).encode())
    files = {"plan.json":o.sha(base/"plan.json")}
    seal = dict(files=files, sources={}, web=hashlib.sha256(b"web").hexdigest(),
                opening=o.sha(old/"start-usage"), nominal={k:0 for k in r.ROUTES})
    write(base/"seal.json", json.dumps(seal).encode())
    approval=o.sha(base/"seal.json")
    assert o.check_seal(p, approval) == seal
    write(base/"web-data", b"changed")
    with pytest.raises(ValueError, match="Seal changed"):
        o.check_seal(p, approval)
    write(base/"web-data", b"web")
    (base/"cost.sqlite").unlink()
    (base/"cost.sqlite").symlink_to(base/"web-data")
    with pytest.raises(ValueError, match="Seal changed"):
        o.check_seal(p, approval)
    (base/"cost.sqlite").unlink()
    (base/"cost.sqlite").symlink_to(old/"cost.sqlite")
    write(base/"plan.json", b"changed")
    with pytest.raises(ValueError, match="Seal changed"):
        o.check_seal(p, approval)


def test_execute_reference_matrix_block_without_dispatch(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from pathlib import Path
    import xml.etree.ElementTree as ET
    import latency_quality as q
    import latency_quality_ops as o
    import latency_dialogue_run as d
    root=Path.cwd()
    for key in ("FIXTURE","SOURCE"):
        monkeypatch.setattr(q,key,root/getattr(q,key).relative_to(q.ROOT))
    monkeypatch.setattr(q,"ROOT",root)
    monkeypatch.setattr(q,"ROUTES_FILE",root/"services/courses/tests/test_cases.py")
    base=tmp_path/"quality1"
    (base/"blocks").mkdir(parents=True,mode=0o700)
    monkeypatch.setattr(o,"BASE",base)
    snapshot=dict(last=0,through=0,spent=0,counts={k:0 for k in r.ROUTES})
    p=r.register(RUN,snapshot,T,{})
    monkeypatch.setattr(d,"billing_check",lambda *args:snapshot)
    monkeypatch.setattr(d,"require_reconciled",lambda *args:None)
    monkeypatch.setattr(o,"ledger",lambda:snapshot)
    monkeypatch.setattr("latency_compare.ledger_rows",lambda *args:[])
    ops=o.QualityOps(p,tmp_path/"router",{},"unused")
    ops.billing_run=RUN
    monkeypatch.setattr(ops,"lock",nullcontext)
    monkeypatch.setattr(ops,"source_hashes",lambda:{})
    monkeypatch.setattr(ops,"verify_seal",lambda *args:None)
    monkeypatch.setattr(ops,"start",lambda *args:None)
    monkeypatch.setattr(ops,"stop",lambda:None)
    monkeypatch.setattr(ops,"drain",lambda:None)
    monkeypatch.setattr(o.Ops,"reconcile",lambda *args:pytest.fail("Unexpected billing"))
    def run(a):
        m=a["metadata"]
        if m["action"]=="matrix":
            xml=ET.Element("testsuite")
            for mode in q.MODES:
                for route in q.routes():
                    t=ET.SubElement(xml,"testcase",name=f"test_voice_matrix[{route[0]}-{mode}]")
                    ET.SubElement(t,"system-out").text="\n".join(
                        f"reference {mode=='auto'} {n} receipt 0.1 verdict 0.2" for n in route)
            rows=q.matrix_rows(ET.tostring(xml,encoding="unicode"),"reference","A")
            return dict(version="A",engine="reference",exit=0,passed=10,failed=0,skipped=0,expected=10,rows=rows)
        return dict(version="A",engine="reference",mode=m["mode"],lesson=m["lesson"],
                    profile="L",rows=[dict(version="A",engine="reference",mode=m["mode"],
                    lesson=m["lesson"],check="draft",kind="draft",outcome="pass",text=True,
                    source=True,edited=True,single=True)])
    monkeypatch.setattr(ops,"run",run)
    first=p["blocks"][0]
    assert len(r.execute_block(p,first["sha"],ops))==23
    assert ops.reconciled_snapshot(p,p["blocks"][1])==snapshot
    with pytest.raises(ValueError):
        r.execute_block(p,first["sha"],ops)


def test_native_operation_caps_and_single_action_blocks():
    import latency_quality as q
    p = plan()
    for a in p["actions"]:
        m = a["metadata"]
        assert a["upper"]["grader"] == q.grader_cap(m)
        if m["engine"] == "reference":
            assert a["upper"]["grader"] == 0
        else:
            assert a["upper"]["grader"] == 4 * q.native_operations(m)
            block, = [b for b in p["blocks"] if a["index"] in b["actions"]]
            assert block["actions"] == [a["index"]]
            assert block["upper"]["grader"] == a["upper"]["grader"]
    assert q.native_operations({"action":"matrix"}) == 52
    assert q.native_operations({"action":"draft"}) == 4
    assert q.native_operations({"action":"c7","case":"A01_T"}) == 6
    assert q.native_operations({"action":"c7","case":"P3_P4","lesson":"hotel"}) == 4


def test_setup_diagnostics_never_persist_untrusted_fields():
    import latency_quality_ops as o
    ok = [{"index":0,"stage":"enroll","ms":100},
          {"index":0,"stage":"response","ms":200,"route":"enrollment","status":503,"duration":90}]
    assert o.setup_from_stdout(json.dumps({"setup":ok,"text":"private"})) == ok
    for bad in [
        [{"index":0,"stage":"enroll","ms":100,"text":"private"}],
        [{"index":0,"stage":[],"ms":100}],
        [{"index":0,"stage":"response","ms":200,"route":["private"],"status":503,"duration":90}],
        [{"index":0,"stage":"response","ms":200,"route":"enrollment","status":503,"duration":-1}],
        [{"index":0,"stage":"enroll","ms":float("nan")}],
        ok * 51,
    ]:
        assert o.safe_setup(bad) == []
    assert o.setup_from_stdout("private raw error") == []


def test_seal_rejects_changed_historical_route_sums(tmp_path, monkeypatch):
    import latency_quality_ops as o
    import latency_block
    base, old = tmp_path/"quality1", tmp_path/"old"
    for d in (base, old):
        d.mkdir(mode=0o700)
    monkeypatch.setattr(o, "BASE", base)
    monkeypatch.setattr(o, "OLD", old)
    monkeypatch.setattr(o, "sources", lambda:{})
    monkeypatch.setattr(latency_block, "tree_hash", lambda *a:"web")
    nominal = {k:0 for k in r.ROUTES}
    monkeypatch.setattr(o, "nominal_usage", lambda snapshot:nominal.copy())
    def write(p, data):
        p.write_bytes(data)
        p.chmod(0o600)
    write(old/"cost.sqlite", b"synthetic")
    write(old/"start-usage", b"synthetic")
    (base/"cost.sqlite").symlink_to(old/"cost.sqlite")
    p = r.register(RUN, dict(spent=0, counts={}), T, {})
    write(base/"plan.json", json.dumps(p).encode())
    seal = dict(files={"plan.json":o.sha(base/"plan.json")}, sources={}, web="web",
                opening=o.sha(old/"start-usage"), nominal=nominal.copy())
    write(base/"seal.json", json.dumps(seal).encode())
    approval = o.sha(base/"seal.json")
    assert o.check_seal(p, approval) == seal
    nominal["grader"] = 460000
    with pytest.raises(ValueError, match="Seal changed"):
        o.check_seal(p, approval)

@pytest.mark.parametrize(("campaign", "flags", "base", "subnet"), [
    ("matrix2", {"COURSES_MATRIX_APPROVED":"1"}, "matrix2", "10.236.17.0/28"),
    ("quality1-A", {"COURSES_QUALITY_APPROVED":"1", "COURSES_DIALOGUE_MODE":"1"}, "quality1", "10.236.11.0/28"),
    ("quality1-D", {"COURSES_QUALITY_APPROVED":"1", "COURSES_DIALOGUE_MODE":"1"}, "quality1", "10.236.12.0/28"),
    ("voice-memory3-A", {"COURSES_VOICE_MEMORY_MODE":"1", "COURSES_DIALOGUE_MODE":"1"}, "voice-memory3-A", "10.236.13.0/28"),
    ("voice-memory3-D", {"COURSES_VOICE_MEMORY_MODE":"1", "COURSES_DIALOGUE_MODE":"1"}, "voice-memory3-D", "10.236.14.0/28"),
])
def test_closed_campaign_isolation(campaign, flags, base, subnet):
    import os
    import subprocess
    import sys
    from pathlib import Path
    folder = Path(__file__).resolve().parent
    env = {k:os.environ[k] for k in ("HOME","PATH") if k in os.environ}
    env.update(flags, COURSES_DIALOGUE_CAMPAIGN=campaign, COURSES_LATENCY_DIAG="1",
               COURSES_TTS_COMPARE="1", COURSES_DIAG_OWNER=RUN, PYTHONDONTWRITEBYTECODE="1")
    code = ("import latency_memory as m; "
            "assert m.BASE.name == " + repr(base) + "; "
            + ("assert m.DIALOGUE_SUBNET[m.CAMPAIGN] == " + repr(subnet)
               if campaign != "matrix2" else
               "assert m.MATRIX and not m.DIALOGUE"))
    subprocess.run([sys.executable, "-c", code], cwd=folder, env=env, check=True)


@pytest.mark.parametrize(("campaign", "flags"), [
    ("matrix1", {}),
    ("matrix1", {"COURSES_MATRIX_APPROVED":"1"}),
    ("quality1-A", {}),
    ("voice-memory3-D", {}),
    ("matrix1", {"COURSES_MATRIX_APPROVED":"1", "COURSES_QUALITY_APPROVED":"1"}),
    ("voice-memory3-B", {"COURSES_VOICE_MEMORY_MODE":"1"}),
    ("../quality1", {}),
])
def test_campaign_rejects_unapproved_or_unknown(campaign, flags):
    from latency_campaign import campaign as select
    with pytest.raises(ValueError):
        select(dict(flags, COURSES_DIALOGUE_CAMPAIGN=campaign))


def test_stack_rejects_mixed_modes_before_any_service():
    import os
    import subprocess
    from pathlib import Path
    stack = Path(__file__).with_name("latency-stack.sh")
    env = {"PATH":os.environ["PATH"], "HOME":"/tmp", "COURSES_LATENCY_ROOT":"/nonexistent",
           "COURSES_ROUTER_ENV":"/nonexistent", "COURSES_TTS_DIRECTORY":"/nonexistent",
           "COURSES_MATRIX_APPROVED":"1", "COURSES_QUALITY_APPROVED":"1"}
    result = subprocess.run(["bash",str(stack),"--allow-paid","A"], env=env,
                            capture_output=True, timeout=5)
    assert result.returncode == 2

@pytest.mark.parametrize(("arm", "campaign", "allowed"), [
    ("A", "voice-memory3-A", True), ("D", "voice-memory3-D", True),
    ("A", "voice-memory3-D", False), ("D", "voice-memory3-A", False),
])
def test_voice3_stack_arm_gate_without_services(tmp_path, arm, campaign, allowed):
    import os
    import subprocess
    from pathlib import Path
    root = tmp_path / "root"
    python = root / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    marker = tmp_path / "calls"
    # Stop at the first arms lookup. No service commands can be reached.
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$TEST_MARKER"\n'
                      'if [ "$1" = "-c" ]; then exit 0; fi\nexit 73\n')
    python.chmod(0o700)
    home = str(tmp_path)
    base = Path(home) / ".local/share/persea-tts-pilot/ll5"
    stack = Path(__file__).with_name("latency-stack.sh")
    env = {"PATH":os.environ["PATH"], "HOME":home, "TEST_MARKER":str(marker),
           "COURSES_LATENCY_ROOT":str(root), "COURSES_ROUTER_ENV":"/unused",
           "COURSES_TTS_DIRECTORY":str(base / campaign), "COURSES_LATENCY_DIAG":"1",
           "COURSES_TTS_COMPARE":"1", "COURSES_DIALOGUE_MODE":"1",
           "COURSES_VOICE_MEMORY_MODE":"1", "COURSES_DIALOGUE_CAMPAIGN":campaign}
    result = subprocess.run(["bash",str(stack),"--allow-paid",arm], env=env,
                            capture_output=True, timeout=5)
    if allowed:
        assert result.returncode != 0 and marker.exists()
        assert "latency_arms.py" in marker.read_text()
    else:
        assert result.returncode == 2 and not marker.exists()

@pytest.mark.parametrize("fault", ["run", "decode", "drain", "stop", "assert_stopped", "reconcile"])
def test_failure_drains_stops_and_reconciles_only_when_stopped(monkeypatch, fault):
    p = plan()
    b = next(b for b in p["blocks"] if p["actions"][b["actions"][0]]["metadata"]["action"] == "draft")
    ops = Fake(p)
    def fail(*args, **kwargs):
        raise RuntimeError(fault)
    if fault == "decode":
        monkeypatch.setattr(r, "decode", fail)
    else:
        monkeypatch.setattr(ops, fault, fail)
    with pytest.raises(RuntimeError, match=fault):
        r.execute_block(p, b["sha"], ops)
    assert ops.events.count("claim") == 1
    assert ops.events[-1] == "quarantine"
    assert "finish" not in ops.events
    if fault in ("stop", "assert_stopped"):
        assert "reconcile" not in ops.events
    if fault in ("run", "decode"):
        assert "drain-incomplete" in ops.events
        assert ops.events[-3:] == ["stop", "reconcile", "quarantine"]


def test_cleanup_errors_preserve_original_and_do_not_reconcile(monkeypatch):
    p = plan()
    b = next(b for b in p["blocks"] if p["actions"][b["actions"][0]]["metadata"]["action"] == "draft")
    ops = Fake(p, fail=True)
    def fail(*args, **kwargs):
        raise ValueError("secondary")
    for name in ("drain", "stop", "quarantine"):
        monkeypatch.setattr(ops, name, fail)
    with pytest.raises(RuntimeError, match="uncertain") as error:
        r.execute_block(p, b["sha"], ops)
    assert len(error.value.__notes__) == 3
    assert "reconcile" not in ops.events


def test_incomplete_drain_attempts_every_started_subject(monkeypatch):
    import latency_quality_ops as q
    import latency_block
    import latency_window_evidence
    import psycopg
    calls = []
    class DB:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, *args): return self
        def fetchone(self): return (True,)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: DB())
    monkeypatch.setattr(latency_block, "load_env", lambda *a: {"COURSES_DSN":"fake"})
    def course(dsn, subject):
        calls.append(("course", subject))
        if subject == "one": raise RuntimeError("course")
    monkeypatch.setattr(latency_block, "wait_drain", course)
    monkeypatch.setattr(latency_window_evidence, "wait_quiescent",
                        lambda dsn, subject: calls.append(("memory", subject)))
    ops = q.QualityOps.__new__(q.QualityOps)
    ops.current = {"arm":"A"}
    ops.credentials = {"memory":"fake"}
    ops.started = ["slot1","slot2"]
    ops.block = {"actions":[0,1,2]}
    ops.plan = {"actions":[dict(slot="slot"+str(i), metadata={"action":"draft"}, subjects=[name])
                           for i,name in enumerate(("one","two","unstarted"),1)]}
    ops.drained = False
    with pytest.raises(RuntimeError, match="course"):
        ops.drain(incomplete=True)
    assert calls == [("course","one"),("memory","one"),("course","two"),("memory","two")]
    assert not ops.drained
