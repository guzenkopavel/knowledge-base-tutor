"""Explicit operator adapter for T013. No provider access on import or preview.

Preparation creates private isolated clusters and builds. Only approve() can
start the paid stack. A fresh seal and a block digest are required for each run.
"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import UUID, uuid4, uuid5

import latency_quality_run as protocol
from latency_voice_ops import Ops, policy, protocol_switches, sha, deep_root, absent
from latency_block import LL, OLD, ROOT, ledger, private_json

from latency_quality_guard import quality_base, verify_plan

BASE = quality_base()
sys.path.insert(0, str(ROOT / "scripts/course-matrix"))
from owned_volume_cleanup import cleanup_other, cleanup_pg


SETUP_STAGES = frozenset(("page", "navigate", "login", "catalog", "enroll", "binding",
                          "input", "mode", "hotel", "ready", "response"))
SETUP_ROUTES = frozenset(("session", "enrollments", "enrollment", "actions", "lesson", "ack", "other"))


def safe_setup(raw):
    """Allow only bounded numeric timings and fixed categories from the browser."""
    if not isinstance(raw, list) or len(raw) > 100:
        return []
    clean = []
    for event in raw:
        if not isinstance(event, dict) or set(event) - {"index", "stage", "ms", "route", "status", "duration"}:
            return []
        if (type(event.get("index")) is not int or event["index"] not in (0, 1)
            or not isinstance(event.get("stage"), str) or event["stage"] not in SETUP_STAGES
            or type(event.get("ms")) is not int or not 0 <= event["ms"] <= 7200000):
            return []
        row = {k: event[k] for k in ("index", "stage", "ms")}
        if event["stage"] == "response":
            if (not isinstance(event.get("route"), str) or event["route"] not in SETUP_ROUTES or type(event.get("status")) is not int
                or not 100 <= event["status"] <= 599 or type(event.get("duration")) is not int
                or not 0 <= event["duration"] <= 7200000):
                return []
            row.update({k: event[k] for k in ("route", "status", "duration")})
        elif set(event) != {"index", "stage", "ms"}:
            return []
        clean.append(row)
    return clean


def setup_from_stdout(stdout):
    # Never persist the raw browser output, errors, URLs or identifiers.
    if not isinstance(stdout, str) or len(stdout) > 4_000_000:
        return []
    try:
        parsed = json.loads(stdout)
    except (ValueError, TypeError):
        return []
    return safe_setup(parsed.get("setup")) if isinstance(parsed, dict) else []


def safe_matrix_errors(stdout):
    allowed = {"AssertionError", "RuntimeError", "ValueError", "TimeoutError",
               "ModuleNotFoundError", "ImportError", "KeyError", "OSError",
               "PermissionError", "ConnectionError", "unknown"}
    if not isinstance(stdout, str) or len(stdout) > 4_000_000:
        return {}
    try:
        data = json.loads(stdout).get("errors", {})
    except (ValueError, AttributeError):
        return {}
    if not isinstance(data, dict) or len(data) > 20:
        return {}
    return {k:v for k,v in data.items()
            if k in {tag+":"+name for tag in ("failure","error") for name in allowed}
            and type(v) is int and 0 < v <= 10}


def nominal_usage(snapshot):
    # Shared historical route sums differ from count × today's tariff.
    from latency_voice_ops import nominal_snapshot
    return nominal_snapshot(OLD/"cost.sqlite", snapshot)


def sources():
    folders = ("apps/courses-web/src", "apps/courses-web/tests", "services/common",
               "services/courses", "services/memory", "services/user_profile",
               "services/agent-profile/src", "services/voice-api/src",
               "services/voice-input/voice_input", "packages", "scripts/course-memory",
               "scripts/course-voice", "scripts/course-pilot", "package-lock.json",
               "KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md")
    from latency_diag import tree_hash as tree
    return dict(candidate=tree(ROOT, folders), parity=tree(LL/"baseline-parity", folders),
                cleanup=sha(ROOT/"scripts/course-matrix/owned_volume_cleanup.py"),
                parityWeb=tree(LL/"baseline-parity", ("apps/courses-web/dist/index.html",
                                                    "apps/courses-web/dist/assets")),
                deepTutor=tree(deep_root(), ("src", "setup.py")),
                deepRuntime=runtime_hash(deep_root()))


def runtime_hash(root):
    """Fingerprint the interpreter and installed distribution metadata without secrets."""
    root = Path(root)
    exe = (root/"venv/bin/python").resolve(strict=True)
    site = list((root/"venv/lib").glob("python*/site-packages"))
    if len(site) != 1:
        raise ValueError("Ambiguous DeepTutor runtime")
    files = sorted(p for pattern in ("*.dist-info/METADATA", "*.dist-info/RECORD")
                   for p in site[0].glob(pattern))
    if not files:
        raise ValueError("Missing DeepTutor distribution metadata")
    h = hashlib.sha256()
    with exe.open("rb") as f:
        for part in iter(lambda:f.read(1024*1024), b""):
            h.update(part)
    for file in files:
        h.update(str(file.relative_to(site[0])).encode()+b"\0")
        h.update(file.read_bytes())
    return h.hexdigest()


def prepare(retain_samples=False):
    from latency_runner import operator_lock
    from latency_diag import provision_courses, cluster, validate_billing_run
    from latency_provision import write_private
    import latency_native_memory as native
    from latency_dialogue_run import require_reconciled
    with operator_lock():
        snapshot = ledger()
        require_reconciled(OLD/"cost.sqlite", snapshot["last"])
        old = json.loads((OLD/"pilot.json").read_text())
        validate_billing_run(old["run"], OLD/"cost.sqlite")
        tariffs = {r: (old["profiles"][r] if r in ("G","X","F") else old[r])["perRequest"]
                   for r in protocol.ROUTES}
        run = str(uuid4())
        if BASE.name == "quality2":
            from quality_parent import verified_parent
            parent = verified_parent(LL, run=run)
            plan = protocol.register_tail(run, snapshot, tariffs, sources(), retain_samples, parent)
        else:
            plan = protocol.register(run, snapshot, tariffs, sources(), retain_samples)
        # Validate tariff policy without allocating the entire series.
        policy(old, snapshot, {r: 0 for r in protocol.ROUTES})
        BASE.mkdir(mode=0o700)
        for folder in ("memory", "review", "samples", "credentials", "blocks"):
            (BASE/folder).mkdir(mode=0o700)
        (BASE/"cost.sqlite").symlink_to((OLD/"cost.sqlite").resolve(strict=True))
        private_json(BASE/"plan.json", plan)
        private_json(BASE/"matrix-no-memory.json", {})
        private_json(BASE/"manifest-setup.json",
                     json.loads((ROOT/"packages/courses-contracts/manifest.a1.json").read_text()))
        for name in ("trace-salt", "memory/proxy"):
            write_private(BASE/name, secrets.token_hex(32))
        previous = native.HOME, native.PORT
        try:
            native.HOME, native.PORT = BASE/"native-pg", 20449
            native.prepare()
            cluster(native.HOME, native.PORT, False)
        finally:
            native.HOME, native.PORT = previous
        for arm, port in (("A",19749), ("D",19949)):
            provision_courses(BASE/("native-"+arm), port)
        for name, flag in (("web-on","1"), ("web-off","0")):
            env = {k: os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            env["VITE_COURSES_LIVE_PREPARE"] = flag
            subprocess.run([str(ROOT/"node_modules/.bin/vite"), "build", "--outDir", str(BASE/name)],
                           cwd=ROOT/"apps/courses-web", env=env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return BASE


def seal():
    from latency_runner import operator_lock
    from latency_block import tree_hash
    with operator_lock():
        plan = json.loads((BASE/"plan.json").read_text())
        verify_plan(plan, sources())
        if ledger() != plan["baseline"] or list(BASE.glob("*.start")) or (BASE/"seal.json").exists():
            raise ValueError("Changed or consumed campaign")
        web = tree_hash(BASE, ("web-on","web-off"))
        files = {p:sha(BASE/p) for p in ("plan.json","manifest-setup.json","trace-salt","memory/proxy","matrix-no-memory.json")}
        private_json(BASE/"seal.json", dict(files=files, web=web, sources=sources(),
                                            opening=sha(OLD/"start-usage"), nominal=nominal_usage(plan["baseline"])))
        return sha(BASE/"seal.json")


def check_seal(plan, approval):
    from latency_block import tree_hash
    st = BASE.lstat()
    if BASE.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o777 != 0o700:
        raise ValueError("Unsafe campaign directory")
    if not secrets.compare_digest(sha(BASE/"seal.json"), approval):
        raise ValueError("Explicit seal approval required")
    seal_data = json.loads((BASE/"seal.json").read_text())
    verify_plan(plan, sources())
    if (seal_data["sources"] != sources() or
        seal_data["files"] != {p:sha(BASE/p) for p in seal_data["files"]} or
        seal_data["web"] != tree_hash(BASE, ("web-on","web-off")) or
        seal_data["opening"] != sha(OLD/"start-usage") or
        seal_data.get("nominal") != nominal_usage(plan["baseline"]) or
        (BASE/"cost.sqlite").resolve(strict=True) != (OLD/"cost.sqlite").resolve(strict=True)):
        raise ValueError("Seal changed")
    return seal_data


class QualityOps(Ops):
    def __init__(self, plan, router, trusted, approval):
        super().__init__(BASE, plan, router, ROOT, trusted, approval, "A")
        self.block = None
        self.group_dir = None
        self.dsn = None
        self.owner = None
        self.memory_launched = False
        self.started = []

    def lock(self):
        return self.operator_lock()

    def assert_stopped(self):
        super().assert_stopped()
        if any((BASE/name/"data/postmaster.pid").exists()
               for name in ("native-pg", "native-A", "native-D")):
            raise ValueError("Owned PostgreSQL still running")
        require_idle()

    def source_hashes(self):
        return sources()

    def verify_seal(self, plan):
        from latency_diag import validate_billing_run
        check_seal(plan, self.approval)
        st = self.router.lstat()
        if self.router.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Unsafe router configuration")
        from dotenv import dotenv_values
        if dotenv_values(self.router).get("OPENROUTER_LLM_MODEL") != "deepseek/deepseek-v4.1-flash-1214":
            raise ValueError("Unapproved model")
        old = json.loads((OLD/"pilot.json").read_text())
        validate_billing_run(old["run"], OLD/"cost.sqlite")
        self.opening_sha = sha(OLD/"start-usage")
        self.billing_run = old["run"]

    def reconciled_snapshot(self, plan, block):
        from latency_dialogue_run import billing_check, require_reconciled
        from latency_quality_guard import private_file
        snap = billing_check(BASE/"cost.sqlite", plan["baseline"]["last"], self.billing_run, plan["total"])
        require_reconciled(BASE/"cost.sqlite", snap["last"])
        if list(BASE.glob("blocks/*.quarantine.json")):
            raise ValueError("Unresolved block")
        # A crash may leave a started block without a quarantine marker. Only
        # a completely finished prefix is admissible, even with an unchanged
        # ledger (for example a reference matrix with no provider requests).
        prior = plan["blocks"][:block["index"]]
        expected_starts = {BASE/("block-"+b["sha"]+".start") for b in prior}
        if set(BASE.glob("block-*.start")) != expected_starts:
            raise ValueError("Incomplete or out-of-order block")
        expected_finished = {BASE/"blocks"/(b["sha"]+".finished.json") for b in prior}
        if set(BASE.glob("blocks/*.finished.json")) != expected_finished:
            raise ValueError("Missing or foreign completion")
        slots = [plan["actions"][i]["slot"] for b in prior for i in b["actions"]]
        if set(BASE.glob("action-*.start")) != {BASE/("action-"+s+".start") for s in slots}:
            raise ValueError("Incomplete or foreign action")
        if set(BASE.glob("blocks/action-*.json")) != {BASE/"blocks"/("action-"+s+".json") for s in slots}:
            raise ValueError("Missing or foreign action evidence")
        expected = plan["baseline"]
        for b in prior:
            private_file(BASE/("block-"+b["sha"]+".start"))
            record = json.loads(private_file(BASE/"blocks"/(b["sha"]+".finished.json")))
            rows = []
            for i in b["actions"]:
                slot = plan["actions"][i]["slot"]
                private_file(BASE/("action-"+slot+".start"))
                rows.extend(json.loads(private_file(BASE/"blocks"/("action-"+slot+".json")))["rows"])
            if (record.get("block") != b["sha"] or record.get("before") != expected
                    or record.get("rowsSha") != protocol.digest(rows)):
                raise ValueError("Changed completion evidence")
            expected = record["snapshot"]
        if snap != expected:
            raise ValueError("Unattributed ledger changes")
        self.before = snap
        return snap

    def claim_block(self, block):
        from latency_dialogue_run import claim
        self.block = block
        claim(BASE/("block-"+block["sha"]+".start"))

    def claim(self, slot):
        from latency_dialogue_run import claim
        if slot not in {self.plan["actions"][i]["slot"] for i in self.block["actions"]}:
            raise ValueError("Unregistered action")
        claim(BASE/("action-"+slot+".start"))
        self.started.append(slot)

    def start(self, arm, engine, block, snapshot):
        from latency_diag import cluster
        from latency_block import wait_http
        import latency_native_memory as native
        if arm not in protocol.ARMS or engine not in protocol.ENGINES or block != self.block:
            raise ValueError("Wrong block")
        self.assert_stopped()
        require_idle()
        self.owner = str(uuid5(UUID(self.plan["run"]), block["sha"]))
        # The logical block identity is stable. Docker ownership is fresh for
        # this start and must never be derived from the registration UUID.
        resource_owner = str(uuid4())
        private_json(BASE/("ownership-"+self.owner+".json"),
                     dict(owner=resource_owner, block=self.owner, arm=arm))
        self.resource_owner = resource_owner
        self.memory_launched = False
        self.arm_dir = BASE
        self.current = dict(arm=arm, engine=engine)
        self.last_arm = arm
        self.drained = False
        self.secret = secrets.token_hex(32)
        self.credentials = json.loads((BASE/"native-pg/credentials.json").read_text())
        old = json.loads((OLD/"pilot.json").read_text())
        cfg, tariffs = policy(old, snapshot, block["upper"])
        if tariffs != self.plan["tariffs"]:
            raise ValueError("Tariff changed")
        # The service receives only the voice routes needed by this block.
        # Unused providers cannot be selected or require a credential.
        cfg["profiles"] = {r:p for r,p in cfg["profiles"].items() if block["upper"][r] > 0}
        self.cfg = cfg
        # Runtime files are unique to the block. pilot.json is the only live
        # stack entry point, replaced after the previous stack has stopped.
        self.assert_stopped()
        temp = BASE/("pilot-"+block["sha"]+".json")
        private_json(temp, cfg)
        runtime = BASE/"pilot.json"
        if runtime.exists():
            if runtime.is_symlink() or not runtime.is_file():
                raise ValueError("Unsafe runtime configuration")
            runtime.unlink()
        os.link(temp, runtime)
        self.native_previous = native.HOME, native.PORT
        native.HOME, native.PORT = BASE/"native-pg", 20449
        for home, port in ((BASE/"native-pg",20449),(BASE/("native-"+arm),19749 if arm=="A" else 19949)):
            cluster(home, port, True)
            self.clusters.append((home,port))
        env = {k:self.trusted[k] for k in ("HOME","PATH","LANG","TMPDIR","USER") if k in self.trusted}
        env.update(COURSES_LATENCY_ROOT=str(ROOT), COURSES_TTS_DIRECTORY=str(BASE),
            COURSES_ROUTER_ENV=str(self.router), COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
            COURSES_DIALOGUE_MODE="1", COURSES_DIALOGUE_CAMPAIGN=BASE.name+"-"+arm,
            COURSES_QUALITY_APPROVED="1", COURSES_QUALITY_ENGINE=engine,
            COURSES_LATENCY_NATIVE_MEMORY="1", COURSES_DIAG_OWNER=self.resource_owner,
            COURSES_LATENCY_NATIVE_DSN_FILE=str(BASE/"native-pg/credentials.json"),
            COURSES_LATENCY_MEMORY_PARALLEL="1", COURSE_SEARCH_TIMEOUT="2", COURSES_CONTEXT_TIMEOUT="15",
            COURSES_HINDSIGHT_OBSERVE_FILE=str(BASE/"hindsight-status"),PYTHONDONTWRITEBYTECODE="1",
            COURSES_DEEPTUTOR_ROOT=str(deep_root()), **protocol_switches(arm))
        if BASE.name == "quality2":
            env["COURSES_QUALITY_TAIL"] = "1"
        # A previous arm may have left a valid-looking client file. Require
        # this launch to publish a fresh one before accepting its readiness.
        from latency_quality_guard import private_file
        client_path = BASE/"memory/client.json"
        if client_path.exists() or client_path.is_symlink():
            private_file(client_path)
            archive = BASE/"memory"/("client-previous-"+self.owner+".json")
            os.link(client_path, archive, follow_symlinks=False)
            client_path.unlink()
        memory = self._launch([str(ROOT/".venv/bin/python"),
            str(ROOT/"scripts/course-pilot/latency_memory.py"),"--start","--allow-paid"],env,ROOT)
        self.memory_launched = True
        wait_http(memory,19942,"/health/ready",360)
        wait_http(memory,19941,"/health",180)
        import time
        until = time.monotonic()+60
        while not (BASE/"memory/client.json").exists():
            if memory.poll() is not None or time.monotonic()>until:
                raise TimeoutError("Memory configuration")
            time.sleep(.2)
        client = json.loads(private_file(client_path))
        client["a"]["memory"] = "http://127.0.0.1:19742"
        client_a = BASE/"memory/client-A.json"
        if client_a.exists():
            if json.loads(client_a.read_text()) != client:
                raise ValueError("Companion binding changed")
        else:
            private_json(client_a, client)
        password = (BASE/"memory/password").read_text().strip()
        aenv = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE",
                                   "COURSES_HINDSIGHT_OBSERVE_FILE") if k in env}
        aenv.update(COMPANION_SERVICE="memory", DATABASE_URL=self.credentials["memory"],
            HINDSIGHT_API_URL="http://127.0.0.1:19941", MEMORY_COURSE_PARALLEL_READ="0",
            **{k:v for k,v in protocol_switches(arm).items() if k.startswith("MEMORY_")},
            PYTHONPATH=str(ROOT/"scripts/course-pilot/hindsight_observer")+os.pathsep+str(LL/"baseline-parity"),
            MEMORY_PROFILE_ROUTES_FILE=str(BASE/"memory/profile.json"),
            PROFILE_MEMORY_ROUTES_FILE=str(BASE/"memory/memory.json"),
            USER_PROFILE_API_URL="http://127.0.0.1:19943", MEMORY_API_URL="http://127.0.0.1:19742",
            COURSES_TIMINGS="1", COURSE_VOICE_TIMINGS="1",
            COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(),
            MEMORY_READ_POOL_SIZE="8", MEMORY_COURSE_POOL_SIZE="4", PROFILE_CREDENTIAL_POOL_SIZE="4",
            PROFILE_REUSE_VIEW_GATE="1", COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15",
            COURSE_SEARCH_TIMEOUT="2", HINDSIGHT_FENCE_DATABASE_URL=
            f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
        baseline = self._launch([str(BASE/"memory/venv/bin/python"),"-m","uvicorn",
            "services.common.python_app:create_app","--factory","--host","127.0.0.1",
            "--no-access-log","--port","19742"],aenv,LL/"baseline-parity")
        wait_http(baseline,19742)
        subjects = [s for i in block["actions"] for s in self.plan["actions"][i]["subjects"]]
        stack_env = dict(env, COURSES_TTS_SUBJECTS=json.dumps([["a","demo",s] for s in subjects]),
                         COURSES_COMPARE_SLOT=block["sha"], COURSES_VOICE_SECRET=self.secret)
        stack = self._launch(["bash",str(ROOT/"scripts/course-pilot/latency-stack.sh"),
                              "--allow-paid",arm],stack_env,ROOT)
        wait_http(stack,19750 if arm=="A" else 19950)

    def run(self, action):
        from latency_block import load_env
        arm, engine = self.current["arm"], self.current["engine"]
        home = BASE/("native-"+arm)
        dsn = load_env(home/"local.env")["COURSES_DSN"]
        trusted = dict(self.trusted, COURSES_DSN=dsn, COURSES_ORIGIN="http://127.0.0.1:"+("19750" if arm=="A" else "19950"),
            COURSES_TTS_DIRECTORY=str(BASE), COURSES_COMPANION_CONFIG=str(BASE/"memory"/("client-A.json" if arm=="A" else "client.json")),
            COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(), COURSES_VOICE_SECRET=self.secret)
        m = action["metadata"]
        if m["action"] == "matrix":
            import latency_quality as quality
            pilot = quality.matrix_pilot(arm, trusted, BASE)
            env = {k:trusted[k] for k in ("HOME","PATH","LANG","TMPDIR","COURSES_DSN","COURSES_ORIGIN",
                   "COURSES_TTS_DIRECTORY","COURSES_COMPANION_CONFIG","COURSE_PILOT_TRACE_SALT",
                   "COURSES_VOICE_SECRET") if k in trusted}
            env.update(LATENCY_ARM=arm, LIVE_VERSION="base" if arm == "A" else "candidate",
                       COURSES_ENGINE=engine, COURSES_ROUTES=engine, COURSES_MV_TEST="1", COURSES_PILOT=pilot,
                       COURSES_QUALITY_MODEL_CAPS=json.dumps({r:action["upper"][r] for r in ("tutor","grader")}))
            env.update(protocol_switches(arm))
        else:
            env = protocol.browser_env(action,trusted,{})
        env.update(COURSES_QUALITY_APPROVED="1", COURSES_TTS_ISOLATED="1", COURSES_TTS_PILOT="synthetic",
                   PILOT_QUALITY_ACTION=action["slot"], COURSES_QUALITY_ENGINE=engine,
                   COURSES_DIAGNOSTIC_APPROVED="1", COURSE_PILOT_ASR="turbo", STT_PROVIDER="whisper-mlx")
        if m["action"] == "matrix":
            cmd = [str(ROOT/".venv/bin/python"),str(ROOT/"scripts/course-pilot/latency_quality.py"),"--matrix",engine]
        else:
            cmd = ["node","--import","tsx","apps/courses-web/tests/latency-quality.ts",m["action"]]
        env["COURSES_DIALOGUE_CAMPAIGN"] = BASE.name+"-"+arm
        if BASE.name == "quality2":
            env["COURSES_QUALITY_TAIL"] = "1"
        if self.plan["retainSamples"]:
            env["COURSES_QUALITY_SAMPLES"] = "1"
        try:
            proc = subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True,timeout=7200)
        except (OSError, subprocess.TimeoutExpired) as exc:
            kind = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "process"
            private_json(BASE/"blocks"/("action-"+action["slot"]+".failure.json"),
                         dict(status="unproven", stage=m["action"], errorType=kind))
            raise ValueError("Action failed or unproven; no retry") from None
        if proc.returncode:
            slot = action["slot"]
            # Record only sanitized setup evidence. The action remains consumed.
            failure = dict(status="unproven", exit=proc.returncode, stage=m["action"],
                           setup=setup_from_stdout(proc.stdout))
            if m["action"] == "matrix":
                failure["errors"] = safe_matrix_errors(proc.stdout)
            private_json(BASE/"blocks"/("action-"+slot+".failure.json"), failure)
            raise ValueError("Action failed or unproven; no retry")
        result = json.loads(proc.stdout)
        if isinstance(result, dict) and "setup" in result:
            result["setup"] = safe_setup(result["setup"])
        return result

    def record(self, slot, rows):
        private_json(BASE/"blocks"/("action-"+slot+".json"), dict(rows=rows))

    def drain(self, *, incomplete=False):
        from latency_block import load_env, wait_drain
        from latency_window_evidence import wait_quiescent
        if not self.started:
            self.drained = True
            return
        if not self.current:
            raise ValueError("Missing active quality scope")
        arm = self.current["arm"]
        errors = []
        by_slot = {self.plan["actions"][i]["slot"]:self.plan["actions"][i] for i in self.block["actions"]}
        for slot in self.started:
            if slot not in by_slot:
                raise ValueError("Unexpected started quality action")
            action = by_slot[slot]
            if action["metadata"]["action"] == "matrix":
                # The delegated matrix owns its own subjects.
                if action["subjects"]:
                    raise ValueError("Unexpected matrix Courses scope")
                continue
            for subject in action["subjects"]:
                try:
                    dsn = load_env(BASE/("native-"+arm)/"local.env")["COURSES_DSN"]
                    present = True
                    if incomplete:
                        # A failed action may stop before creating an enrollment.
                        # Absence is acceptable only for cleanup, never for evidence.
                        import psycopg
                        with psycopg.connect(dsn, autocommit=True, connect_timeout=5,
                                options="-c default_transaction_read_only=on -c statement_timeout=1000") as db:
                            present = db.execute("""SELECT EXISTS(SELECT 1 FROM memory_dispatch
                                WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s)""",
                                (subject,)).fetchone()[0]
                    if present:
                        wait_drain(dsn,subject)
                except BaseException as exc:
                    errors.append(exc)
                try:
                    wait_quiescent(self.credentials["memory"],subject)
                except BaseException as exc:
                    errors.append(exc)
        if errors:
            for exc in errors[1:]:
                errors[0].add_note("Additional drain failure: " + type(exc).__name__)
            raise errors[0]
        self.drained = True

    def stop(self):
        from latency_block import stop
        from latency_diag import cluster
        import latency_native_memory as native
        errors = []
        for proc in reversed(self.processes):
            try: stop(proc)
            except Exception as exc: errors.append(type(exc).__name__)
        if not errors: self.processes.clear()
        for home,port in reversed(self.clusters):
            try: cluster(home,port,False)
            except Exception as exc: errors.append(type(exc).__name__)
        if not errors: self.clusters.clear()
        # Only a successful drain and stopped local writers permit volume removal.
        if self.current and self.memory_launched:
            try:
                if self.drained and not errors:
                    private_json(BASE/("drained-"+self.owner+".json"),
                                 dict(block=self.owner, owner=self.resource_owner, arm=self.current["arm"]))
                cleanup(self.owner, self.current["arm"])
            except Exception as exc:
                errors.append(type(exc).__name__)
        self.memory_launched = False
        if hasattr(self,"native_previous"):
            native.HOME,native.PORT = self.native_previous
            del self.native_previous
        self.current = None
        if errors: raise ValueError("Cleanup unproven")
        self.assert_stopped()

    def reconcile(self):
        from latency_dialogue_run import require_reconciled
        snapshot = ledger()
        if snapshot == self.before:
            # No new dispatch means there is no new provider usage to fetch.
            require_reconciled(BASE/"cost.sqlite", snapshot["last"])
            return
        super().reconcile()

    def finish(self, block, rows, before):
        from latency_dialogue_run import billing_check, require_reconciled
        snap = billing_check(BASE/"cost.sqlite", before["last"], self.billing_run, self.plan["total"])
        require_reconciled(BASE/"cost.sqlite", snap["last"])
        from latency_compare import ledger_rows
        entries = ledger_rows(before["last"])
        from collections import Counter
        counts = Counter(r[4] for r in entries)
        voices = {v: self.plan["actions"][i]["metadata"].get("profile")
                  for i in block["actions"] for v in self.plan["actions"][i]["voices"]}
        if any(r[4] in ("G","X","F") and
               (voices.get(r[2]) != r[4] or type(r[3]) is not int or r[3] < 0 or r[3] >= 48)
               for r in entries):
            raise ValueError("Unbound voice dispatch")
        if (any(r[1] != self.billing_run or r[5] in ("reserved","dispatched") for r in entries)
            or set(counts)-set(protocol.ROUTES)
            or any(counts[r]>block["upper"][r] for r in counts)):
            raise ValueError("Block dispatch exceeded registration")
        private_json(BASE/"blocks"/(block["sha"]+".finished.json"),
                     dict(block=block["sha"], before=before, snapshot=snap,
                          counts=dict(counts), rowsSha=protocol.digest(rows)))

    def quarantine(self, block):
        private_json(BASE/"blocks"/(block["sha"]+".quarantine.json"),dict(status="unproven"))


def resource_prefix(arm, campaign=None):
    campaign = BASE.name if campaign is None else campaign
    if campaign not in ("quality1", "quality2") or arm not in protocol.ARMS:
        raise ValueError("Invalid quality resource scope")
    return "persea-latency5-"+campaign+"-"+arm


def require_idle():
    """Refuse to adopt an existing listener or Docker resource."""
    import socket
    from latency_block import PORTS
    for port in (*PORTS, 19749, 19949, 20449):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    for arm in protocol.ARMS:
        prefix = resource_prefix(arm)
        for kind, name in (("container",prefix+"-hs"),("container",prefix+"-pg"),("network",prefix+"-net")):
            r = subprocess.run(["docker",kind,"inspect", "--format", "{{.Id}}",name],
                               capture_output=True,text=True,timeout=15)
            if not absent(r):
                raise ValueError("Existing quality resource")


def cleanup(owner, arm):
    from latency_quality_guard import private_file
    logical = UUID(owner)
    if str(logical) != owner or arm not in protocol.ARMS:
        raise ValueError("Invalid resource arm")
    prefix = resource_prefix(arm)
    marker = BASE/("ownership-"+owner+".json")
    if not marker.exists():
        # Inspection is read-only. A matching name cannot establish ownership.
        subprocess.run(["docker","container","inspect","--format","{{.Id}}",prefix+"-hs"],
                       capture_output=True,text=True,timeout=15)
        raise ValueError("Foreign or unproven resource ownership")
    record = json.loads(private_file(marker))
    if (logical.version != 5 or set(record) != {"owner","block","arm"}
        or record["block"] != owner or record["arm"] != arm):
        raise ValueError("Foreign resource ownership")
    fresh = UUID(record["owner"])
    if str(fresh) != record["owner"] or fresh.version != 4:
        raise ValueError("Fresh resource ownership unproven")
    receipt = BASE/("drained-"+owner+".json")
    drained = receipt.exists()
    if drained and json.loads(private_file(receipt)) != record:
        raise ValueError("Drain receipt mismatch")

    def present(kind, name):
        result = subprocess.run(["docker",kind,"inspect","--format","{{.Id}}",name],
                                capture_output=True,text=True,timeout=15)
        return not absent(result)

    # Helpers verify labels, mounts and volume identity, then remove by ID.
    if present("container",prefix+"-hs"):
        cleanup_other("container",prefix+"-hs",str(fresh),run=subprocess.run)
    if not present("container",prefix+"-pg"):
        raise ValueError("Owned PostgreSQL disappearance unproven")
    cleanup_pg(prefix+"-pg",str(fresh),True,ROOT/"deploy/postgres/provision.sh",
               run=subprocess.run,preserve=not drained)
    if present("network",prefix+"-net"):
        cleanup_other("network",prefix+"-net",str(fresh),run=subprocess.run)


def approve(seal_sha, block_sha, router, trusted):
    plan = json.loads((BASE/"plan.json").read_text())
    ops = QualityOps(plan,router,trusted,seal_sha)
    if BASE.name == "quality2":
        from quality_parent import verified_parent
        parent = verified_parent(LL, run=plan["run"])
        return protocol.execute_block(plan, block_sha, ops, parent=parent)
    return protocol.execute_block(plan, block_sha, ops)
