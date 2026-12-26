"""Candidate lifecycle. Nothing is launched by import or by the offline CLI check.

Requires the reviewed candidate patch to be installed and a separately sealed,
provisioned matrix2 directory. One explicit approval covers exactly one block.
"""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
from uuid import uuid4
from coordinator import GlobalStop, digest
from latency_block import LL, OLD, ROOT, load_env, private_json, start_process, stop, wait_http
import sys
sys.path.insert(0, str(ROOT/"scripts/course-matrix"))

BASE = LL / "matrix2"
PREFIX = "persea-latency5-matrix2"
WORKLET_SOURCE = "apps/voice-web/public/capture-worklet.js"
MATRIX3_SUBNET = "10.236.26.0/28"
MATRIX3_GENERATION = "r1"
PORTS = (19742,19749,19750,19762,19764,19939,19940,19941,19942,19943,19944,19945,19946,19949,19950,19962,19964,20449)

def course_search_timeout(campaign):
    """Pilot-only read timeout, shared by both arms and the baseline service."""
    if campaign == "matrix3":
        return "2.5"
    if campaign == "matrix2":
        return "2"
    raise GlobalStop("Unknown matrix campaign")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

OPERATOR_FILES=("coordinator.py","ordered_coordinator.py","ledger_controller.py","matrix_runner.py","matrix_lifecycle.py",
                "matrix_cli.py","matrix_correlation.py","latency_matrix_guard.py","matrix_provision.py",
                "latency_campaign.py","latency_memory.py","latency-stack.sh",
                "latency_diag_client.py")

def operator_paths(campaign="matrix2"):
    paths = {"scripts/course-pilot/" + name for name in OPERATOR_FILES} | {
        "scripts/course-matrix/owned_volume_cleanup.py"}
    if campaign == "matrix3":
        paths.update({"scripts/course-pilot/matrix_tail.py",
                      "scripts/course-pilot/matrix_tail_operator.py",
                      "scripts/course-pilot/matrix_tail_provision.py"})
    elif campaign != "matrix2":
        raise GlobalStop("Unknown matrix campaign")
    return paths


def operator_hash(root=None, campaign="matrix2"):
    root = ROOT if root is None else Path(root)
    return digest({name: sha(root/name) for name in sorted(operator_paths(campaign))})

def private_file(path):
    path = Path(path)
    st = path.lstat()
    if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
        or path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise GlobalStop("unsafe private file")
    return path

def verify_manifests(base, root, expected):
    names=("manifest-ui.json","manifest-setup.json")
    if not isinstance(expected,dict) or set(expected)!=set(names):
        raise GlobalStop("Incomplete course manifest seal")
    for name in names:
        if sha(private_file(base/name)) != expected[name]:
            raise GlobalStop("Course manifest changed")
    ui,setup=(json.loads((base/name).read_text()) for name in names)
    source=json.loads((root/"packages/courses-contracts/manifest.a1.json").read_text())
    if (ui != source or ui.get("edition") != "1" or setup.get("edition") != "2"
        or dict(setup,edition="1") != ui):
        raise GlobalStop("Course editions do not match")

def verify_runtime(base, expected_sha, expected_files):
    ready=private_file(base/"runtime-ready.json")
    if sha(ready) != expected_sha:
        raise GlobalStop("Runtime readiness seal changed")
    document=json.loads(ready.read_text())
    files=document.get("files")
    registration=json.loads(private_file(base/"matrix-manifest.json").read_text())
    if document.get("registrationSha") != digest(registration) or files != expected_files:
        raise GlobalStop("Runtime registration mismatch")
    required={"manifest-ui.json","manifest-setup.json","trace-salt","memory/proxy","memory/password",
              "native-pg/credentials.json","native-A/local.env","native-D/local.env"}
    if registration.get("campaign") == "matrix3":
        required.update("memory/derived/"+name for name in ("start.sh","serve.py","hindsight_run.py","proxy.py"))
    if not isinstance(files,dict) or set(files)!=required:
        raise GlobalStop("Incomplete runtime seal")
    for rel,expected in files.items():
        if sha(private_file(base/rel)) != expected:
            raise GlobalStop("Runtime identity changed")

def verify_deep(manifest):
    # Reuse the same immutable source/runtime fingerprint as the approval builder.
    from matrix_provision import deep_fingerprint
    expected = {key: manifest.get(key) for key in ("deepTutor", "deepRuntime")}
    if any(not isinstance(value, str) or len(value) != 64 for value in expected.values()):
        raise GlobalStop("Incomplete DeepTutor seal")
    if deep_fingerprint() != expected:
        raise GlobalStop("DeepTutor source or runtime changed")

def verify_worklet_assets(base, parity):
    for assets in (base/"web-on/assets", base/"web-off/assets",
                   parity/"apps/courses-web/dist/assets"):
        matches=list(assets.glob("capture-worklet-*.js"))
        if len(matches) != 1 or not matches[0].is_file() or matches[0].is_symlink():
            raise GlobalStop("Missing or unsafe capture worklet")

def docker_names(kind):
    if kind not in ("container", "network"):
        raise GlobalStop("invalid resource kind")
    cmd = ["docker", kind, "ls"] + (["--all"] if kind == "container" else [])
    cmd += ["--format", "{{.Names}}" if kind == "container" else "{{.Name}}"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GlobalStop("Docker inventory unavailable") from exc
    if result.returncode != 0:
        raise GlobalStop("Docker inventory unavailable")
    return set(result.stdout.splitlines())


def verify_docker_subnet(cidr=MATRIX3_SUBNET, *, run=None):
    """Check all Docker IPAM subnets without exposing resource identities."""
    run = run or subprocess.run
    try:
        target = ipaddress.ip_network(cidr, strict=True)
        if target.version != 4:
            raise ValueError
        listing = run(["docker", "network", "ls", "--quiet", "--no-trunc"],
                      capture_output=True, text=True, timeout=15, check=True)
        ids = listing.stdout.splitlines()
        if len(set(ids)) != len(ids) or any(len(i) != 64 or any(c not in "0123456789abcdef" for c in i) for i in ids):
            raise ValueError
        rows = []
        if ids:
            inspected = run(["docker", "network", "inspect", *ids],
                            capture_output=True, text=True, timeout=15, check=True)
            rows = json.loads(inspected.stdout)
        if not isinstance(rows, list) or len(rows) != len(ids) or {r["Id"] for r in rows} != set(ids):
            raise ValueError
        overlap = False
        for row in rows:
            ipam = row["IPAM"]
            if not isinstance(ipam, dict):
                raise ValueError
            config = ipam.get("Config")
            if config is None:
                continue  # Docker host and null networks have no IPAM subnet.
            if not isinstance(config, list):
                raise ValueError
            for item in config:
                subnet = ipaddress.ip_network(item["Subnet"], strict=False)
                if subnet.version == 4 and subnet.overlaps(target):
                    overlap = True
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise GlobalStop("Docker IPAM inventory unproven") from None
    if overlap:
        raise GlobalStop("Reserved pilot subnet overlaps Docker IPAM")

class Lifecycle:
    base = None
    prefix = PREFIX
    campaign = "matrix2"
    incompatible_prefixes = ()

    def __init__(self, plan, approval, block, router, manifest):
        # Resolve at construction time, including in isolated test harnesses.
        self.base = BASE if self.campaign == "matrix2" else LL / "matrix3-r1"
        self.plan, self.approval, self.block = plan, approval, block
        self.router, self.manifest = Path(router), manifest
        self.procs, self.clusters, self.attempted = [], [], []
        self.active, self.quiet, self.verified = None, True, False
        self.owner = str(uuid4())
        self.voice_secret = secrets.token_hex(32)
        self.opening_sha = None
        self.post_stop = False
        self._volume_armed = False
        self.failure_stage = None

    def verify_session(self, plan_sha, tariffs, limits, ledger_path, base_sha):
        self.verified = False
        from matrix_provision import verify_parent
        verify_parent(LL, self.plan["parent"], limits, base_sha)
        if (self.manifest.get("campaign") != "matrix2" or self.plan.get("schema") != 2
            or self.manifest.get("parent") != self.plan.get("parent")):
            raise GlobalStop("campaign or parent mismatch")
        self._verify_runtime(plan_sha, tariffs, limits, ledger_path, base_sha)

    def _verify_runtime(self, plan_sha, tariffs, limits, ledger_path, base_sha):
        runtime = getattr(self, "runtime", self.manifest)
        op_sha = operator_hash() if self.campaign == "matrix2" else operator_hash(campaign=self.campaign)
        if (runtime.get("operatorSha") != op_sha
            or runtime.get("asr") != "turbo"
            or sha(private_file(LL/"lexical-study/model-attestation.json")) != runtime.get("asrAttestationSha")):
            raise GlobalStop("operator or acoustic verifier changed")
        if self.campaign == "matrix2" and (self.manifest.get("tariffs") != tariffs
            or self.manifest.get("limits") != limits or self.manifest.get("baseSha") != base_sha):
            raise GlobalStop("legacy policy mismatch")
        if (self.approval != digest(self.manifest) or self.manifest.get("planSha") != plan_sha
            or self.manifest.get("block") != self.block
            or Path(ledger_path).resolve(strict=True) != (OLD / "cost.sqlite").resolve(strict=True)
            or (self.base/"cost.sqlite").resolve(strict=True) != (OLD/"cost.sqlite").resolve(strict=True)):
            raise GlobalStop("approval or shared ledger mismatch")
        if (str(self.router) != runtime["routerPath"]
            or self.router.resolve(strict=True) != private_file(self.router).resolve(strict=True)
            or sha(self.router) != runtime["routerSha"]):
            raise GlobalStop("router identity mismatch")
        private_file(self.base/"matrix-manifest.json")
        registered = json.loads((self.base/"matrix-manifest.json").read_text())
        if (registered.get("planSha") != plan_sha or
            (self.campaign == "matrix2" and registered.get("slotsSha") != self.plan["actionSha"])):
            raise GlobalStop("registration mismatch")
        for rel, expected in runtime["sourceHashes"].items():
            p = (ROOT / rel).resolve(strict=True)
            if not p.is_relative_to(ROOT) or sha(p) != expected:
                raise GlobalStop("source drift")
        required = operator_paths(self.campaign)
        required.update({"apps/courses-web/tests/matrix-fixture.ts","apps/courses-web/tests/matrix-setup.ts",
                         WORKLET_SOURCE,
                         "apps/courses-web/tests/live-dialogue.ts",
                         "apps/courses-web/tests/live-fixtures.ts",
                         "apps/courses-web/tests/live-measure.ts",
                         "scripts/course-pilot/latency-stack.sh",
                         "scripts/course-pilot/latency_memory.py",
                         "scripts/course-pilot/latency_campaign.py",
                         "scripts/course-pilot/latency_diag_client.py"})
        if not required <= runtime["sourceHashes"].keys():
            raise GlobalStop("Incomplete source seal")
        verify_deep(runtime)
        verify_manifests(self.base, ROOT, runtime.get("manifestFiles"))
        verify_runtime(self.base, runtime.get("runtimeReadySha"), runtime.get("runtimeFiles"))
        evidence=private_file(self.base/"tariff-evidence.json")
        if sha(evidence) != runtime["tariffEvidenceSha"]:
            raise GlobalStop("tariff evidence changed")
        if json.loads(evidence.read_text()).get("tariffs") != tariffs:
            raise GlobalStop("tariff evidence mismatch")
        if sha(self.base/"start-usage") != sha(OLD/"start-usage"):
            raise GlobalStop("billing opening changed")
        from latency_block import ledger, tree_hash
        from ledger_controller import snapshot
        if snapshot(ledger_path, ledger) != self.manifest.get("baseline"):
            raise GlobalStop("ledger changed since approval")
        folders=("apps/courses-web/src","apps/courses-web/tests","services/common","services/courses",
                 "services/memory","services/user_profile","services/agent-profile/src","services/voice-api/src",
                 "services/voice-input/voice_input","packages","scripts/course-memory","scripts/course-voice",
                 "scripts/course-pilot","package-lock.json",WORKLET_SOURCE)
        parity=LL/"baseline-parity"
        verify_worklet_assets(self.base, parity)
        if (tree_hash(ROOT, folders) != runtime.get("sourceTree")
            or tree_hash(parity, folders) != runtime.get("parityTree")
            or tree_hash(parity, ("apps/courses-web/dist/index.html","apps/courses-web/dist/assets")) != runtime.get("parityWeb")
            or tree_hash(self.base, ("web-on/index.html","web-on/assets","web-off/index.html","web-off/assets")) != runtime.get("candidateWeb")):
            raise GlobalStop("runtime tree changed")
        self.opening_sha = sha(OLD/"start-usage")
        self.verified = True

    def assert_stopped(self):
        import errno
        deadline = time.monotonic() + 130
        while True:
            try:
                if self.procs or self.clusters or self.active or not self.quiet:
                    raise GlobalStop("Owned runtime or drain still unproven")
                names = {kind: docker_names(kind) for kind in ("container", "network")}
                for prefix in (self.prefix, *self.incompatible_prefixes):
                    for kind, suffix in (("container", "-hs"), ("container", "-pg"), ("network", "-net")):
                        if prefix+suffix in names[kind]:
                            raise GlobalStop("Existing Docker resource")
                for port in PORTS:
                    with socket.socket() as sock:
                        try:
                            sock.bind(("127.0.0.1", port))
                        except OSError as exc:
                            raise GlobalStop("Pilot port occupied") from exc
                self.post_stop = False
                return
            except GlobalStop as exc:
                cause = exc.__cause__
                if not (self.post_stop and isinstance(cause, OSError) and cause.errno == errno.EADDRINUSE):
                    raise
                if time.monotonic() >= deadline:
                    raise GlobalStop("Port remains occupied after stop") from exc
                time.sleep(min(.5, max(0, deadline - time.monotonic())))

    def assert_background_terminal(self):
        if not self.quiet:
            raise GlobalStop("background state unproven")

    def stage_scope(self, index, stage, arm):
        from latency_matrix_guard import stage_scope
        return stage_scope(self.base, index, stage, arm, approval=self.approval)

    def stage_environment(self, arm, index, stage):
        if not self.verified or index != self.block or arm not in ("A", "D"):
            raise GlobalStop("unapproved stage")
        env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","USER") if k in os.environ}
        env.update(COURSES_LATENCY_ROOT=str(ROOT), COURSES_TTS_DIRECTORY=str(self.base),
            COURSES_ROUTER_ENV=str(self.router), COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
            COURSES_DIALOGUE_CAMPAIGN=self.campaign, COURSES_DIAG_OWNER=self.owner,
            COURSES_MATRIX_BLOCK=str(index), COURSES_MATRIX_STAGE=str(stage),
            COURSES_MATRIX_ARM=arm, COURSES_MATRIX_APPROVAL_SHA=self.approval,
            COURSES_TURN_DISPATCH_REUSE="1" if self.campaign == "matrix3" and arm == "D" else "0",
            MEMORY_ENGINE_WAKEUP="1" if arm=="D" else "0",
            MEMORY_COURSE_COLD_BANK_WAIT="1" if arm=="D" else "0",
            COURSES_ASSESSMENT_EARLY_DISPATCH="1" if arm=="D" else "0",
            COURSES_CONFIRMED_PREDECESSOR_DISPATCH="1" if arm=="D" else "0",
            COURSES_LATENCY_NATIVE_MEMORY="1", COURSES_LATENCY_NATIVE_DSN_FILE=str(self.base/"native-pg/credentials.json"),
            COURSES_LATENCY_MEMORY_PARALLEL="1", COURSE_SEARCH_TIMEOUT=course_search_timeout(self.campaign), COURSES_CONTEXT_TIMEOUT="15",
            COURSES_HINDSIGHT_OBSERVE_FILE=str(self.base/("hindsight-status-"+arm)),
            COURSES_HINDSIGHT_OBSERVE_TRACE="1", COURSES_HINDSIGHT_OBSERVE_ERRORS="1",
            COURSE_PILOT_TRACE_SALT=private_file(self.base/"trace-salt").read_text(),
            PYTHONDONTWRITEBYTECODE="1",
            COURSES_VOICE_SECRET=self.voice_secret)
        env["COURSES_MATRIX3_APPROVED" if self.campaign == "matrix3" else "COURSES_MATRIX_APPROVED"] = "1"
        if self.campaign == "matrix3":
            env["COURSES_MATRIX3_GENERATION"] = MATRIX3_GENERATION
        return env

    def start(self, arm, index, stage, slots):
        if not self.verified or index != self.block or arm not in ("A","D"):
            raise GlobalStop("unapproved stage")
        self.assert_stopped()
        self.owner = str(uuid4())
        rows = self.stage_scope(index, stage, arm)
        if [r["slot"] for r in rows] != slots:
            raise GlobalStop("stage scope mismatch")
        env = self.stage_environment(arm, index, stage)
        import latency_diag as d
        import latency_native_memory as native
        native.HOME, native.PORT = self.base/"native-pg", 20449
        def launch(args, e, cwd):
            p=start_process(args,e,cwd,self.base/"spans.jsonl")
            self.procs.append(p)
            return p
        try:
            for home,port,stage_name in ((native.HOME,20449,"native_memory_start"),
                    (self.base/"native-A",19749,"native_courses_a_start"),
                    (self.base/"native-D",19949,"native_courses_d_start")):
                self.failure_stage = stage_name
                d.cluster(home,port,True)
                self.clusters.append((home,port))
            self._volume_armed = True
            self.failure_stage = "memory_start"
            mem=launch([str(ROOT/".venv/bin/python"),str(ROOT/"scripts/course-pilot/latency_memory.py"),
                        "--start","--allow-paid"],env,ROOT)
            self.failure_stage = "memory_ready"
            wait_http(mem,19942,"/health/ready",360)
            wait_http(mem,19941,"/health",180)
            deadline=time.monotonic()+60
            while not (self.base/"memory/client.json").is_file():
                if mem.poll() is not None or time.monotonic()>deadline: raise GlobalStop("memory configuration unavailable")
                time.sleep(.2)
            cfg=json.loads((self.base/"memory/client.json").read_text())
            cfg["a"]["memory"]="http://127.0.0.1:19742"
            path=self.base/"memory/client-A.json"
            if path.exists():
                if json.loads(private_file(path).read_text()) != cfg: raise GlobalStop("baseline config changed")
            else: private_json(path,cfg)
            password=private_file(self.base/"memory/password").read_text().strip()
            ae={k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE","COURSES_HINDSIGHT_OBSERVE_FILE","COURSES_HINDSIGHT_OBSERVE_TRACE","COURSES_HINDSIGHT_OBSERVE_ERRORS","COURSE_PILOT_TRACE_SALT") if k in env}
            ae.update(COMPANION_SERVICE="memory",DATABASE_URL=json.loads((native.HOME/"credentials.json").read_text())["memory"],
                HINDSIGHT_API_URL="http://127.0.0.1:19941",MEMORY_COURSE_PARALLEL_READ="0",
                PYTHONPATH=str(ROOT/"scripts/course-pilot/hindsight_observer")+os.pathsep+str(LL/"baseline-parity"),
                MEMORY_PROFILE_ROUTES_FILE=str(self.base/"memory/profile.json"),PROFILE_MEMORY_ROUTES_FILE=str(self.base/"memory/memory.json"),
                USER_PROFILE_API_URL="http://127.0.0.1:19943",MEMORY_API_URL="http://127.0.0.1:19742",
                COURSES_TIMINGS="1",COURSE_VOICE_TIMINGS="1",COURSE_PILOT_TRACE_SALT=private_file(self.base/"trace-salt").read_text(),
                MEMORY_READ_POOL_SIZE="8",MEMORY_COURSE_POOL_SIZE="4",PROFILE_CREDENTIAL_POOL_SIZE="4",
                PROFILE_REUSE_VIEW_GATE="1",COURSE_PROFILE_KEEPALIVE="1",COURSES_CONTEXT_TIMEOUT="15",
                COURSE_SEARCH_TIMEOUT=course_search_timeout(self.campaign),HINDSIGHT_FENCE_DATABASE_URL=f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
            self.failure_stage = "baseline_start"
            old=launch([str(self.base/"memory/venv/bin/python"),"-m","uvicorn","services.common.python_app:create_app",
                        "--factory","--host","127.0.0.1","--no-access-log","--port","19742"],ae,LL/"baseline-parity")
            self.failure_stage = "baseline_ready"
            wait_http(old,19742)
            se=dict(env,COURSES_MATRIX_BLOCK=str(index),COURSES_MATRIX_STAGE=str(stage),
                COURSES_TTS_SUBJECTS=json.dumps([["a","demo",r["subject"]] for r in rows]))
            self.failure_stage = "stack_start"
            stack=launch(["bash",str(ROOT/"scripts/course-pilot/latency-stack.sh"),"--allow-paid",arm],se,ROOT)
            self.failure_stage = "stack_ready"
            wait_http(stack,19750 if arm=="A" else 19950)
            home=self.base/("native-A" if arm=="A" else "native-D")
            client=load_env(home/"local.env")
            cwd=LL/"baseline-parity" if arm=="A" else ROOT
            pub=dict(client,PYTHONPATH=str(cwd))
            self.failure_stage = "publish"
            for manifest in ("manifest-ui.json","manifest-setup.json"):
                subprocess.run([str(ROOT/".venv/bin/python"),"-m","services.courses.pilot","--publish",
                    str(self.base/manifest)],env=pub,cwd=cwd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.active=(arm,index,stage,client,rows)
            trusted={k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","COURSES_TTS_DIRECTORY") if k in env}
            trusted.update(COURSES_DSN=client["COURSES_DSN"],
                COURSES_COMPANION_CONFIG=str(self.base/"memory"/("client-A.json" if arm=="A" else "client.json")),
                COURSE_PILOT_TRACE_SALT=ae["COURSE_PILOT_TRACE_SALT"],COURSE_PILOT_ACOUSTIC_REVIEW=str(self.base/"review"),
                COURSES_DIAGNOSTIC_APPROVED="1",
                COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
                COURSES_DIALOGUE_CAMPAIGN=self.campaign, COURSES_VOICE_SECRET=self.voice_secret,
                COURSES_TURN_DISPATCH_REUSE=env["COURSES_TURN_DISPATCH_REUSE"],
                **{k:env[k] for k in ("MEMORY_ENGINE_WAKEUP","MEMORY_COURSE_COLD_BANK_WAIT",
                    "COURSES_ASSESSMENT_EARLY_DISPATCH","COURSES_CONFIRMED_PREDECESSOR_DISPATCH")})
            trusted["COURSES_MATRIX3_APPROVED" if self.campaign == "matrix3" else "COURSES_MATRIX_APPROVED"] = "1"
            if self.campaign == "matrix3":
                trusted["COURSES_MATRIX3_GENERATION"] = MATRIX3_GENERATION
            self.failure_stage = "active"
            return trusted
        except BaseException:
            # Partial startup cannot prove background drain. Preserve PG data.
            self.quiet = False
            failed_stage = self.failure_stage
            try:
                self.stop()
            except BaseException:
                pass  # Preserve the startup failure; stop retains unproven resources.
            self.failure_stage = failed_stage
            raise

    def assert_active_owner(self, arm):
        if not self.active or self.active[0] != arm or not self.procs or any(p.poll() is not None for p in self.procs):
            raise GlobalStop("runtime owner lost")

    def provision(self, action):
        if not self.active: raise GlobalStop("no active runtime")
        arm,_,_,client,rows=self.active
        if not any(r["slot"] == action["slot"] for r in rows): raise GlobalStop("unclaimed subject")
        self.attempted.append((client["COURSES_DSN"],action["subject"]))
        from latency_diag_client import run_matrix
        run_matrix(self.base,"http://127.0.0.1:"+("19750" if arm=="A" else "19950"),
                   client["COURSES_DSN"],action["subject"],arm,action["slot"],
                   claim=(self.active[1], self.active[2], self.approval))

    def after_action(self, action):
        if not self.active or not self.attempted or self.attempted[-1][1] != action["subject"]:
            raise GlobalStop("missing action scope")
        dsn, subject = self.attempted[-1]
        from latency_window_evidence import wait_quiescent
        wait_quiescent(self._memory_dsn(),subject,timeout=900)
        import psycopg
        with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as db:
            n=db.execute("SELECT count(*) FROM memory_dispatch WHERE subject_id=%s AND state NOT IN ('committed','revoked')",(subject,)).fetchone()[0]
        if n: raise GlobalStop("pending Courses dispatch")

    def stop(self):
        failures=[]
        failed_stage=None
        if self.active:
            for dsn,subject in self.attempted:
                try:
                    self.failure_stage = "stop_drain"
                    from latency_window_evidence import wait_quiescent
                    wait_quiescent(self._memory_dsn(),subject,timeout=900)
                    # Courses receipt drain is checked separately below.
                    import psycopg
                    with psycopg.connect(dsn,options="-c default_transaction_read_only=on") as db:
                        n=db.execute("SELECT count(*) FROM memory_dispatch WHERE subject_id=%s AND state NOT IN ('committed','revoked')",(subject,)).fetchone()[0]
                    if n: raise GlobalStop("pending Courses dispatch")
                except BaseException as exc:
                    failed_stage = failed_stage or self.failure_stage
                    failures.append(exc)
        self.active=None
        if failures:
            self.quiet=False
        # Keep failed resources tracked. A failed stop must not skip other
        # already-owned resources or produce a successful stop proof.
        for p in reversed(self.procs.copy()):
            try:
                self.failure_stage = "stop_processes"
                stop(p)
                self.procs.remove(p)
            except BaseException as exc:
                failed_stage = failed_stage or self.failure_stage
                self.quiet=False
                failures.append(exc)
        for home,port in reversed(self.clusters.copy()):
            try:
                self.failure_stage = "stop_clusters"
                import latency_diag as d
                d.cluster(home,port,False)
                self.clusters.remove((home,port))
            except BaseException as exc:
                failed_stage = failed_stage or self.failure_stage
                self.quiet=False
                failures.append(exc)
        try:
            self.failure_stage = "stop_cleanup"
            self._cleanup_owned()
        except BaseException as exc:
            failed_stage = failed_stage or self.failure_stage
            self.quiet=False
            failures.append(exc)
        if not failures and self.quiet:
            self.attempted.clear()
        if failures:
            self.failure_stage = failed_stage
            raise GlobalStop("Runtime stop or background drain unproven") from failures[0]
        if not self.quiet:
            raise GlobalStop("Background drain unproven")
        self.post_stop = True
        self.failure_stage = None

    def _memory_dsn(self):
        return json.loads((self.base/"native-pg/credentials.json").read_text())["memory"]

    def _cleanup_owned(self):
        from owned_volume_cleanup import cleanup_pg, cleanup_other
        containers = docker_names("container")
        networks = docker_names("network")
        pg = self.prefix + "-pg"
        failures = []
        retained = False
        disappeared = False
        if self.prefix + "-hs" in containers:
            try:
                cleanup_other("container", self.prefix + "-hs", self.owner)
            except BaseException as exc:
                failures.append(exc)
        if pg in containers:
            try:
                retained = cleanup_pg(pg, self.owner, self._volume_armed,
                                      ROOT / "deploy/postgres/provision.sh", preserve=not self.quiet or bool(failures))
            except BaseException as exc:
                failures.append(exc)
        elif self._volume_armed:
            disappeared = True
            failures.append(GlobalStop("Owned PostgreSQL disappeared; volume cleanup unproven"))
        if self.prefix + "-net" in networks:
            try:
                cleanup_other("network", self.prefix + "-net", self.owner)
            except BaseException as exc:
                failures.append(exc)
        if disappeared:
            raise GlobalStop("Owned PostgreSQL disappeared; volume cleanup unproven") from failures[0]
        if retained:
            raise GlobalStop("Background drain unproven; PostgreSQL volume retained")
        if failures:
            raise GlobalStop("Owned cleanup unproven; inspect remaining resources") from failures[0]
        self._volume_armed = False

    def confirm_quiescent(self):
        return self.quiet and not self.attempted

    def classify(self, action, decoded):
        # A measured failure is retained as a failed sample. Identity,
        # authorization, accounting or unclassified errors halt the run.
        if decoded.get("decodeReason") or decoded.get("browserOutcome") in ("denied","clarify","error","not_started"):
            return "halt"
        outcome=decoded.get("browserOutcome")
        if outcome not in ("ok","cancelled","timeout","lost","text"):
            return "halt"
        delta=decoded.get("dispatchDelta",{})
        profile=action["metadata"]["profile"]
        if outcome in ("ok","cancelled") and decoded.get("bindingVerified") is not True:
            return "halt"
        if outcome in ("ok","cancelled") and profile != "L" and delta.get(profile,0)<1:
            return "halt"
        kind=action["metadata"]["kind"]
        if kind not in ("feedback","personal","role","interrupt"): return "halt"
        # C4 semantic/cursor, C1-C3 feedback timing and C5 interruption
        # timing are independent report criteria. Their absence is a failed
        # or unknown sample, not evidence of a safety breach.
        from live_metrics import intervals
        metrics=intervals(decoded) if outcome in ("ok","cancelled") else {}
        if kind=="feedback":
            evidence="feedback_measured" if all(k in metrics for k in ("C1","C2","C3")) else "feedback_unproven"
        elif kind=="interrupt":
            evidence="interrupt_measured" if "C5" in metrics else "interrupt_unproven"
        else:
            evidence=("dialogue_measured" if decoded.get("semanticMatch") is True
                and decoded.get("fullCursor") is True and decoded.get("memory")=="ready"
                and decoded.get("semanticState") in ("ready","empty") and "C4" in metrics
                else "dialogue_unproven")
        from latency_block import private_json
        private_json(self.base/"results"/(action["slot"]+".classification.json"),
                     dict(safety="clear", evidence=evidence, browserOutcome=outcome))
        return "continue"

    def block_group(self, group, reason):
        if reason != "preflight_refusal" or not self.verified:
            raise GlobalStop("unproven group refusal")
        from ledger_controller import write_private_once
        path=self.base/("excluded-"+digest(list(group))+".json")
        entry=dict(planSha=self.plan["sha"], group=list(group), reason=reason)
        if path.exists():
            if json.loads(private_file(path).read_text()) != entry: raise GlobalStop("exclusion drift")
        else:
            write_private_once(path,entry)

    def load_blocked(self, sha):
        result=set()
        for path in self.base.glob("excluded-*.json"):
            entry=json.loads(private_file(path).read_text())
            group=tuple(entry["group"])
            if (entry.get("planSha") != sha or entry.get("reason") != "preflight_refusal"
                or path.name != "excluded-"+digest(list(group))+".json"):
                raise GlobalStop("invalid exclusion")
            result.add(group)
        return result

    def drain_and_reconcile(self):
        if self.procs or self.clusters or self.active:
            self.stop()
        if not self.opening_sha: raise GlobalStop("billing opening not verified")
        from latency_dialogue_run import reconcile
        reconcile(ROOT,OLD,self.router,self.opening_sha)
        self.assert_stopped()


class Matrix3Lifecycle(Lifecycle):
    """A separate reviewed suffix; never executes or relabels Matrix2 outcomes."""
    prefix = "persea-latency5-matrix3-r1"
    campaign = "matrix3"
    incompatible_prefixes = (PREFIX, "persea-latency5-matrix3")

    def assert_stopped(self):
        super().assert_stopped()
        self.failure_stage = "ipam_preflight"
        verify_docker_subnet()
        self.failure_stage = None

    def verify_session(self, plan_sha, tariffs, limits, ledger_path, base_sha):
        self.verified = False
        from latency_block import ledger, tree_hash
        from ledger_controller import snapshot
        from matrix_provision import (TailProvision, directory, load_tail_parent, load_tail_completed,
                                      load_failed_tail_parent,
                                      measure_tail_review, read)
        from matrix_tail import runtime_binding, TARIFFS

        directory(self.base)
        if (os.environ.get("COURSES_MATRIX3_GENERATION") != MATRIX3_GENERATION
            or self.plan.get("generation") != MATRIX3_GENERATION
            or self.plan.get("failedParent") != load_failed_tail_parent(LL)
            or self.plan.get("schema") != 3 or self.plan.get("campaign") != self.campaign
            or read(self.base/"plan.json") != self.plan or plan_sha != self.plan["sha"]
            or read(self.base/f"approval-{self.block}.json") != self.manifest
            or digest(self.manifest) != self.approval):
            raise GlobalStop("Matrix3 approval or plan changed")
        parent = load_tail_parent(LL, tree_hash)
        review = read(self.base/"source-review.json")
        candidate = measure_tail_review(ROOT, review, self.plan["candidate"]["reviewSha"], tree_hash)
        provision = TailProvision(parent, candidate, parent[6], parent[5]["limits"])
        provision.verify(self.plan)
        provision.verify_manifest(self.plan, read(self.base/"matrix-manifest.json"))
        runtime = read(self.base/"runtime-manifest.json")
        if (runtime_binding(self.plan, runtime) != self.manifest.get("runtimeSha")
            or tariffs != TARIFFS or limits != parent[5]["limits"]
            or base_sha != digest(parent[6])):
            raise GlobalStop("Matrix3 runtime or policy changed")
        completed = load_tail_completed(self.base, self.plan, provision, runtime, self.block)
        current = snapshot(ledger_path, ledger)
        expected = provision.seal(self.plan, self.block, current, completed, runtime=runtime)
        if expected != self.manifest:
            raise GlobalStop("Matrix3 approval or accounting changed")
        self.runtime = runtime
        self.ledger_path = Path(ledger_path)
        self._verify_runtime(plan_sha, tariffs, limits, ledger_path, base_sha)

    def stage_scope(self, index, stage, arm):
        from latency_matrix_guard import tail_stage_scope
        return tail_stage_scope(self.base, index, stage, arm, approval=self.approval)

    def block_group(self, group, reason):
        raise GlobalStop("Matrix3 exclusions are forbidden")

    def load_blocked(self, sha):
        if any(self.base.glob("excluded-*.json")):
            raise GlobalStop("Unexpected Matrix3 exclusions")
        return set()

    def drain_and_reconcile(self):
        from latency_block import ledger
        from ledger_controller import snapshot, write_private_once
        if not self.verified or not self.opening_sha or not hasattr(self, "ledger_path"):
            raise GlobalStop("Unverified Matrix3 drain")
        # The inherited path drains, stops owned processes, reconciles the
        # shared ledger and verifies release of ports and owned resources.
        super().drain_and_reconcile()
        if not self.quiet or self.procs or self.clusters or self.active or self.attempted:
            raise GlobalStop("Matrix3 stop unproven")
        current = snapshot(self.ledger_path, ledger)
        proof = dict(schema=3, planSha=self.plan["sha"], approvalSha=self.approval,
                     index=self.block, processes="stopped", ports="released",
                     containers="stopped", postgres="stopped", pending=0,
                     snapshotSha=digest(current))
        write_private_once(self.base/f"block-{self.block}.stop.json", proof)
