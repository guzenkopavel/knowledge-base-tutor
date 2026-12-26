from contextlib import closing
from contextlib import redirect_stdout
import io
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

PREP = Path(__file__).resolve().parent
ROOT = PREP.parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = module("draft_runner", PREP / "latency_dialogue_run.py")
driver = module("dialogue_driver", ROOT / "scripts/course-pilot/latency_dialogues.py")


def write(path, value):
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    path.chmod(0o600)


class DraftTests(unittest.TestCase):
    def test_continuation_binds_only_unstarted_slot_and_remaining_caps(self):
        import latency_block
        previous = self.home / "dialogue2"
        previous.mkdir()
        base = self.home / "dialogue3"
        run = str(uuid4())
        rows = runner.slots(run)
        counts = dict.fromkeys(runner.EXTRA, 0)
        write(previous / "plan.json", dict(run=run, slots=rows, baseline={"counts": counts}))
        for name in ("seal.json", "instrumentation-source.tar.gz", "run.start", rows[0]["slot"] + ".start"):
            write(previous / name, "fixture")
        write(previous / (rows[0]["slot"] + ".json"), {"dispatches": {"memory": 60, "tutor": 13}})
        current = dict(counts, memory=60, tutor=13)
        with patch.object(latency_block, "ledger", return_value=dict(counts=current, through=73, last=73)):
            self.assertEqual(runner.campaign_slots(base, run), [rows[1]])
            self.assertEqual(runner.allowances(base), dict(runner.EXTRA, memory=188, tutor=71))
            with self.assertRaises(ValueError):
                runner.campaign_slots(base, str(uuid4()))
            write(previous / (rows[1]["slot"] + ".start"), "fixture")
            with self.assertRaises(ValueError):
                runner.allowances(base)
        switches = runner.campaign_switches(base)
        self.assertEqual(set(switches), {"D"})
        self.assertEqual(switches["D"]["COURSES_CONFIRMED_PREDECESSOR_DISPATCH"], "1")

    def test_campaign_propagates_to_browser_and_generated_stack(self):
        import subprocess
        base = self.home / ".local/share/persea-tts-pilot/ll5/dialogue2"
        base.mkdir(parents=True, mode=0o700)
        (base / "trace-salt").write_text("synthetic")
        env = runner.runtime_environment(base, ROOT, self.home / "unused.env", str(uuid4()))
        env["HOME"] = str(self.home)
        self.assertEqual(env["COURSES_DIALOGUE_CAMPAIGN"], "dialogue2")
        for arm in "AD":
            browser = runner.browser_environment(env, base, ROOT, arm, "synthetic-dsn",
                "synthetic-origin", {"memory": "synthetic", "user-profile": "synthetic"},
                "synthetic-subject", "synthetic-secret")
            self.assertEqual(browser["COURSES_DIALOGUE_CAMPAIGN"], "dialogue2")
            self.assertEqual(browser["COURSES_TTS_DIRECTORY"], str(base))
        bad = dict(env)
        bad.pop("COURSES_DIALOGUE_CAMPAIGN")
        with self.assertRaises(ValueError):
            runner.browser_environment(bad, base, ROOT, "A", "", "",
                                       {"memory": "", "user-profile": ""}, "", "")
        # Generate the real launch files in a disposable directory without starting services.
        code = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import latency_memory as m
m.BASE = Path(sys.argv[2])
m.WORK = m.BASE / 'memory/derived'
m.prepare()
assert '10.236.4.0/28' in (m.WORK / 'start.sh').read_text()
assert 'persea-latency5-dialogue2' in (m.WORK / 'start.sh').read_text()
assert 'persea-latency5-dialogue2' in (m.WORK / 'hindsight_run.py').read_text()
"""
        result = subprocess.run([os.sys.executable, "-B", "-c", code, str(PREP), str(base)],
                                cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.base = self.home / ".local/share/persea-tts-pilot/ll5/dialogue1"
        self.base.mkdir(parents=True, mode=0o700)
        for sub in ("memory", "credentials", "native-pg", "native-pg/data"):
            (self.base / sub).mkdir(mode=0o700)
        self.run = str(uuid4())
        self.rows = runner.slots(self.run)
        write(self.base / "plan.json", {"run": self.run, "slots": self.rows})
        write(self.base / "seal.json", {"config": {"plan.json": hashlib.sha256(
            (self.base / "plan.json").read_bytes()).hexdigest()}})
        self.subject = self.rows[0]["subject"]
        self.login = self.base / "credentials" / (self.subject + ".token")
        write(self.login, "fixture-token")
        data = self.base / "native-pg/data"
        write(data / "postmaster.pid", "12345\n" + str(data) + "\n0\n20449\n")
        write(self.base / "native-pg/.provisioned",
              dict(data=str(data), port=20449, version=17, pid=12345))
        memory = "postgresql://companion_memory:fixture@127.0.0.1:20449/companion_memory"
        profile = "postgresql://companion_user_profile:fixture@127.0.0.1:20449/companion_user_profile"
        write(self.base / "native-pg/credentials.json", {"memory": memory, "user-profile": profile})
        write(self.base / "memory/client-A.json", {"a": {"tenant": "demo", "memory": "http://127.0.0.1:19742",
              "agent": "http://127.0.0.1:19944", "operator": "http://127.0.0.1:19945"}})
        write(self.base / "control.sock", "")
        self.env = dict(COURSE_DIALOGUE_SUBJECT=self.subject, COURSE_DIALOGUE_LOGIN_FILE=str(self.login),
                        COURSES_TTS_DIRECTORY=str(self.base), LATENCY_ARM="A", LIVE_VERSION="base",
                        COURSES_ORIGIN="http://127.0.0.1:19750",
                        COURSES_DSN="postgresql://companion_courses:fixture@127.0.0.1:19749/companion_courses",
                        COURSE_DIALOGUE_MEMORY_DSN=memory, COURSE_DIALOGUE_PROFILE_DSN=profile,
                        COURSES_COMPANION_CONFIG=str(self.base / "memory/client-A.json"),
                        COURSES_TTS_ISOLATED="1", COURSES_TTS_PILOT="synthetic", COURSES_MV_TEST="1",
                        COURSES_DIALOGUE_APPROVED="1")

    def test_plan_unique_and_bound(self):
        self.assertEqual([r["arm"] for r in self.rows], ["A", "D"])
        self.assertEqual(len({r[k] for r in self.rows for k in ("slot", "subject")}), 4)
        self.assertEqual(driver.dialogue_binding(self.env, self.base), "fixture-token")
        for field, value in (("LATENCY_ARM", "D"), ("COURSE_DIALOGUE_LOGIN_FILE", "/wrong")):
            with self.assertRaises(ValueError):
                driver.dialogue_binding(dict(self.env, **{field: value}), self.base)
        write(self.base / "plan.json", {"run": self.run, "slots": self.rows, "tampered": True})
        with self.assertRaises(ValueError):
            driver.dialogue_binding(self.env, self.base)

    def test_guard_real_contract_without_service(self):
        original = Path.lstat
        socket_path = self.base / "control.sock"
        def lstat(path, *args, **kwargs):
            if path == socket_path:
                s = original(path)
                return os.stat_result((stat.S_IFSOCK | 0o600, *tuple(s)[1:]))
            return original(path, *args, **kwargs)
        with patch.object(Path, "home", return_value=self.home), patch.object(Path, "lstat", lstat):
            driver.guard(self.env)
            for key, value in (("COURSES_DIALOGUE_APPROVED", "0"), ("COURSES_LATENCY_DRY", "1"),
                               ("COURSES_ORIGIN", "http://127.0.0.1:19950"),
                               ("COURSE_DIALOGUE_MEMORY_DSN", "postgresql://wrong@127.0.0.1:20449/companion_memory")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    driver.guard(dict(self.env, **{key: value}))

    def test_caps_and_unexpected_dispatch(self):
        counts = dict(G=4, F=4, X=4, grader=10, memory=100, tutor=50)
        policy = lambda: dict(perRequest=22000, requests=1, microUsd=22000)
        old = dict(total=10_000_000, run=self.run, profiles={k: policy() for k in "GFX"},
                   memory=policy(), tutor=policy(), grader=policy())
        snap = dict(counts=counts, spent=2_000_000, through=1, last=1)
        cfg = runner.config(snap, old)
        self.assertEqual(cfg["profiles"], {})
        self.assertEqual(cfg["memory"]["requests"], 348)
        self.assertEqual(cfg["tutor"]["requests"], 134)
        self.assertEqual(sum(runner.EXTRA[k]*v for k,v in runner.TARIFFS.items()), 7_304_000)
        with self.assertRaises(ValueError):
            runner.config(dict(snap, spent=4_000_000), old)
        row = (2, self.run, "random", 0, "memory", "unknown", 22000)
        self.assertEqual(runner.check_delta([row], self.run, runner.EXTRA), {"memory": 1})
        for bad in (("G", "unknown"), ("memory", "dispatched"), ("grader", "unknown")):
            with self.assertRaises(ValueError):
                runner.check_delta([(2, self.run, "random", 0, bad[0], bad[1], 22000)], self.run, runner.EXTRA)
        with self.assertRaises(ValueError):
            runner.check_delta([row], str(uuid4()), runner.EXTRA)

    def test_one_shot_atomic(self):
        target = self.base / "once.start"
        def try_claim(_):
            try:
                runner.claim(target)
                return True
            except FileExistsError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(try_claim, range(16))), 1)

    def test_decode_completed_and_diagnostic(self):
        steps = [("personal", "fixture"), ("window", "")]
        good = [{"type": "step", "step": 1, "scope": "personal", "status": "completed", "semanticState": "empty"},
                {"type": "step", "step": 2, "scope": "window", "status": "confirmed", "window": "correction",
                 "profileBeforeCorrection": 0, "profileAfter": 1}]
        encode = lambda rows: b"\n".join(json.dumps(x).encode() for x in rows)
        self.assertTrue(runner.decode_result(encode(good), b"", 0, steps)["valid"])
        summary = dict(type="summary", status="unproven", failures=["semantic_unavailable"],
                       diagnostic=["profile_correction_missing"])
        stderr = b"AssertionError: dialogue evidence incomplete\n"
        self.assertFalse(runner.decode_result(encode(good + [summary]), stderr, 1, steps)["valid"])
        for out, err, code in ((good, stderr, 1), (good[:1] + [summary], stderr, 1),
                               (good + [summary], b"unexpected failure", 1),
                               (good + [dict(summary, diagnostic=["unknown"])], stderr, 1),
                               ([dict(good[0], status="not_started"), good[1], summary], stderr, 1),
                               ([dict(good[0], semanticState="unavailable"), good[1]], b"", 0),
                               ([good[0], dict(good[1], profileAfter=True)], b"", 0),
                               ([good[0], dict(good[1], window="withdrawal")], b"", 0)):
            with self.assertRaises(ValueError):
                runner.decode_result(encode(out), err, code, steps)

    def test_real_timeline_to_decoder(self):
        def source(name):
            return dict(source_id=name,source_rev=1,persona="tutor",scene="",branch="main")
        class Driver:
            def __init__(self):
                self.failures, self.fact_source, self.last_semantic = [], None, "ready"
                self.withdrawn = False
                self.state = {"agentId": "mentor"}
            def start(self): pass
            def select(self, *a): pass
            def lesson(self, **kw): pass
            def chat(self, text, **kw):
                if "оговорился" in text: self.fact_source = source("correction")
                if "Ещё я играю на гитаре" in text: self.fact_source = source("guitar")
                if "больше не играю на альте" in text:
                    self.fact_source, self.withdrawn = source("withdrawal"), True
                return {"text": "synthetic"}
            def packet(self, **kw):
                return {"facts": [{"field": "music.instrument", "value": "альт"},
                                  {"field": "music.instrument", "value": "гитара"}], "commitments": []}
        for missing_window in (False, True):
            fake = Driver()
            def profile(*a):
                return {("гитара", "active")} if fake.withdrawn else {("альт", "active"), ("гитара", "active")}
            with patch.object(driver, "profile_values", side_effect=profile), \
                 patch.object(driver, "completed_windows", return_value=0), \
                 patch.object(driver, "explicit_violation", return_value=False), \
                 patch.object(driver, "check_answer"), patch.object(driver, "check_commitments"), \
                 patch("latency_mentor_evidence.check_persona_packet", return_value={}):
                def evidence(n, text):
                    return ["current_guitar"] if n == 21 else []
                def wait(*a, **kw):
                    if missing_window: raise TimeoutError()
                output = io.StringIO()
                with patch.object(driver, "answer_evidence", side_effect=evidence), redirect_stdout(output):
                    with self.assertRaisesRegex(AssertionError, "dialogue evidence incomplete"):
                        driver.run_timeline(fake, driver.STEPS, wait, lambda *a, **kw: None,
                                            None, None, "synthetic")
                decoded = runner.decode_result(output.getvalue().encode(),
                    b"AssertionError: dialogue evidence incomplete\n", 1, driver.STEPS)
                self.assertFalse(decoded["valid"])
                if missing_window:
                    self.assertEqual(decoded["records"][19]["status"], "skipped")
                else:
                    self.assertIn("answer_21_current_guitar_unproven", decoded["diagnostic"])
                rows = [json.loads(x) for x in output.getvalue().splitlines()]
                rows[0]["semanticState"] = "unavailable"
                with self.assertRaisesRegex(ValueError, "semantic evidence"):
                    runner.decode_result(b"\n".join(json.dumps(x).encode() for x in rows),
                        b"AssertionError: dialogue evidence incomplete\n", 1, driver.STEPS)

    def test_diagnostic_with_unconfirmed_windows(self):
        steps = [("window", ""), ("personal", "больше не играю на альте"), ("window", "")]
        records = [dict(type="step", step=1, scope="window", status="unproven", window="correction"),
                   dict(type="step", step=2, scope="personal", status="skipped"),
                   dict(type="step", step=3, scope="window", status="unproven", window="withdrawal"),
                   dict(type="summary", status="unproven", failures=[], diagnostic=["window_unconfirmed"])]
        output = b"\n".join(json.dumps(r).encode() for r in records)
        self.assertFalse(runner.decode_result(output, b"AssertionError: dialogue evidence incomplete", 1, steps)["valid"])

    def test_partial_records_are_sanitized(self):
        output = json.dumps(dict(type="step", step=1, scope="personal", status="unproven",
                                 errorType="TimeoutError", failureStage="voice_playback",
                                 private="never retained")).encode()
        clean = runner.partial_records(output, [("personal", "fixture")])
        self.assertEqual(clean, [dict(step=1, scope="personal", status="unproven",
                                      errorType="TimeoutError", failureStage="voice_playback")])
        for unknown in ("private text", ["bad"], None):
            bad = json.dumps(dict(type="step", step=1, scope="personal", status="unproven",
                                  errorType=unknown, failureStage="voice_playback")).encode()
            self.assertEqual(runner.partial_records(bad, [("personal", "fixture")]),
                             [dict(step=1, scope="personal", status="unproven",
                                   errorType="reported_exception")])
        self.assertEqual(runner.partial_records(b"not json", [("personal", "fixture")]), [])

    def test_billing_requires_coverage(self):
        import sqlite3
        path = self.base / "cost.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE billing_window(seq INTEGER, through_id INTEGER)")
            db.execute("CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT)")
            db.execute("CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER)")
            db.execute("INSERT INTO billing_window VALUES(1,2)")
            db.execute("INSERT INTO dispatch VALUES(?, 's', 0, 'memory', 'unknown')", (self.run,))
        runner.require_reconciled(path, 2)
        with self.assertRaises(ValueError):
            runner.require_reconciled(path, 3)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE billing_window SET through_id=0")
        with self.assertRaises(ValueError):
            runner.billing_check(path, 0, self.run, 10_000_000)

    def test_switches_are_explicit(self):
        self.assertEqual(set(runner.switches("A").values()), {"0"})
        self.assertEqual(set(runner.switches("D").values()), {"1"})
        with self.assertRaises(ValueError):
            runner.switches("B")


"""Offline fake-only orchestration tests. No service imports or network."""
from contextlib import ExitStack, nullcontext
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from uuid import uuid4

P = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("draft", P / "latency_dialogue_run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def module(name, **kwargs):
    obj = types.ModuleType(name)
    obj.__dict__.update(kwargs)
    return obj


class FakeRun(unittest.TestCase):
    def exercise(self, fail_reconcile=False, d_only=False):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            home = Path(tmp)
            base, root, old = home / ("dialogue3" if d_only else "dialogue1"), home / "project", home / "old"
            for d in (base / "memory", base / "native-pg", root, old):
                d.mkdir(parents=True)
            router = home / "router.fixture"
            router.write_text("fixture")
            router.chmod(0o600)
            (base / "seal.json").write_text("{}")
            (base / "memory/client.json").write_text(json.dumps({"a": {"memory": "fixture"}}))
            (base / "memory/password").write_text("fixture")
            (base / "trace-salt").write_text("x" * 32)
            (base / "native-pg/credentials.json").write_text(json.dumps({"memory": "fixture", "user-profile": "fixture"}))
            run = str(uuid4())
            rows = runner.slots(run)
            if d_only:
                rows = [rows[1]]
            plan = dict(run=run, baseline=dict(last=0), slots=rows, limits=dict(runner.EXTRA),
                        switches=runner.campaign_switches(base), billingOpeningSha="fixture")
            cfg = dict(run=run, total=10_000_000)
            state = dict(last=0, events=[], launches=[], calls=[])
            events = state["events"]

            def launch(args, env, cwd, log):
                kind = "stack-" + args[-1] if args[0] == "bash" else (
                    "memory" if "--start" in args else "baseline-memory")
                events.append("start-" + kind)
                state["launches"].append((kind, dict(env)))
                return types.SimpleNamespace(kind=kind)

            def stop(proc):
                events.append("stop-" + proc.kind)

            def child(args, **kwargs):
                events.append("driver")
                state["last"] += 2
                output = [dict(type="step", step=1, scope="personal", status="completed", semanticState="ready")]
                return subprocess.CompletedProcess(args, 0, b"\n".join(json.dumps(r).encode() for r in output), b"")

            def delta(after):
                return [(after + 1, run, "slot", 0, "memory", "unknown", 22000),
                        (after + 2, run, "slot2", 0, "tutor", "unknown", 22000)]

            def reconcile(*args):
                events.append("reconcile")
                if fail_reconcile:
                    raise ValueError("fixture reconciliation unavailable")

            def write(path, obj):
                path.write_text(json.dumps(obj))

            mods = {
                "latency_runner": module("latency_runner", operator_lock=nullcontext),
                "latency_block": module("latency_block", ledger=lambda: dict(last=state["last"], spent=0),
                    load_env=lambda _: {"COURSES_DSN": "fixture"}, private_json=write, start_process=launch,
                    stop=stop, wait_http=lambda *a: None,
                    wait_drain=lambda *a: events.append("courses-drain")),
                "latency_diag_client": module("latency_diag_client", run=lambda *a: events.append("register")),
                "latency_compare": module("latency_compare", ledger_rows=delta),
                "latency_diag": module("latency_diag", cluster=lambda *a: None, accounting=lambda: dict(last=state["last"])),
                "latency_native_memory": module("latency_native_memory"),
                "latency_dialogues": module("latency_dialogues", STEPS=[("personal", "fixture")]),
            }
            stack.enter_context(patch.dict(sys.modules, mods))
            stack.enter_context(patch.object(sys, "path", list(sys.path)))
            class FakeOS:
                environ = {"COURSES_ROUTER_ENV": str(router)}
                def __getattr__(self, key):
                    import os
                    return getattr(os, key)
            stack.enter_context(patch.object(runner, "os", FakeOS()))
            for name, fn in {
                "paths": lambda: (home, old, root, base), "validate": lambda _: (plan, cfg),
                "wait_background": lambda *a: dict(confirmedWindows=1), "reconcile": reconcile,
                "require_reconciled": lambda *a: events.append("statement-covered"),
                "billing_check": lambda *a: events.append("billing-check"),
                "cleanup": lambda *a: events.append("cleanup"),
            }.items():
                stack.enter_context(patch.object(runner, name, fn))
            stack.enter_context(patch.object(runner.subprocess, "run", child))
            if fail_reconcile:
                with self.assertRaises(ValueError):
                    runner.run(hashlib.sha256((base / "seal.json").read_bytes()).hexdigest())
            else:
                runner.run(hashlib.sha256((base / "seal.json").read_bytes()).hexdigest())
            return state

    def test_full_lifecycle_and_flags(self):
        state = self.exercise()
        events = state["events"]
        self.assertEqual(events.count("driver"), 2)
        self.assertLess(events.index("stop-stack-A"), events.index("reconcile"))
        self.assertLess(events.index("reconcile"), events.index("statement-covered"))
        self.assertLess(events.index("statement-covered"), events.index("start-stack-D"))
        envs = dict(state["launches"])
        for key in runner.memory_switches("A"):
            self.assertEqual(envs["memory"][key], "1")
            self.assertEqual(envs["baseline-memory"][key], "0")
            self.assertEqual(envs["stack-A"][key], "0")
            self.assertEqual(envs["stack-D"][key], "1")
        self.assertEqual(envs["stack-A"]["COURSES_ASSESSMENT_EARLY_DISPATCH"], "0")
        self.assertEqual(envs["stack-D"]["COURSES_ASSESSMENT_EARLY_DISPATCH"], "1")
        self.assertEqual(events[-1], "cleanup")

    def test_reconcile_failure_never_starts_d(self):
        state = self.exercise(True)
        self.assertNotIn("start-stack-D", state["events"])
        self.assertEqual(state["events"][-1], "cleanup")

    def test_d_only_never_starts_a(self):
        state = self.exercise(d_only=True)
        self.assertEqual(state["events"].count("driver"), 1)
        self.assertNotIn("start-stack-A", state["events"])
        self.assertNotIn("start-baseline-memory", state["events"])
        env = dict(state["launches"])["stack-D"]
        self.assertEqual(env["COURSES_CONFIRMED_PREDECESSOR_DISPATCH"], "1")
        self.assertEqual(env["COURSES_DIALOGUE_CAMPAIGN"], "dialogue3")

