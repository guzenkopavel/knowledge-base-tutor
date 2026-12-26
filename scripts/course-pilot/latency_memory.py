"""Prepare or start a separate, explicitly paid Hindsight/Memory pilot."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRY_DIR = os.getenv("COURSES_LATENCY_DRY_DIR", "dry1")
if DRY_DIR not in ("dry1", "dry2"):
    raise ValueError("Unknown dry directory")
DIAG = os.getenv("COURSES_LATENCY_DIAG") == "1"
COMPARE = os.getenv("COURSES_TTS_COMPARE") == "1"
RESUME = os.getenv("COURSES_TTS_COMPARE_RESUME") == "1"
BUNDLE = os.getenv("COURSES_TTS_BUNDLE") == "1"
MATRIX = os.getenv("COURSES_MATRIX_APPROVED") == "1" or os.getenv("COURSES_MATRIX3_APPROVED") == "1"
QUALITY = os.getenv("COURSES_QUALITY_APPROVED") == "1"
DIALOGUE = os.getenv("COURSES_DIALOGUE_MODE") == "1"
from latency_campaign import campaign
CAMPAIGN = campaign()
MATRIX3 = CAMPAIGN == "matrix3"
if MATRIX3 and os.environ.get("COURSES_MATRIX3_GENERATION") != "r1":
    raise ValueError("Matrix3 requires the r1 generation")
if not MATRIX3 and "COURSES_MATRIX3_GENERATION" in os.environ:
    raise ValueError("Unexpected Matrix3 generation")
DIALOGUE_SUBNET = {"dialogue1": "10.236.2.0/28", "dialogue2": "10.236.4.0/28",
                   "dialogue3": "10.236.5.0/28", "voice-memory1-A": "10.236.6.0/28",
                   "voice-memory1-D": "10.236.7.0/28",
                   "voice-memory2-A": "10.236.8.0/28", "voice-memory2-D": "10.236.9.0/28",
                   "quality1-A": "10.236.11.0/28", "quality1-D": "10.236.12.0/28",
                   "quality2-A": "10.236.23.0/28", "quality2-D": "10.236.24.0/28",
                   "voice-memory3-A": "10.236.13.0/28", "voice-memory3-D": "10.236.14.0/28",
                   "voice-memory4-A": "10.236.15.0/28", "voice-memory4-D": "10.236.16.0/28",
                   "voice-memory5-A": "10.236.21.0/28", "voice-memory5-D": "10.236.22.0/28"}
if CAMPAIGN != "dialogue1" and not DIALOGUE and not (MATRIX and CAMPAIGN in ("matrix2", "matrix3")):
    raise ValueError("Dialogue campaign requires dialogue mode")
if MATRIX and (CAMPAIGN not in ("matrix2", "matrix3") or not DIAG or not COMPARE or RESUME or BUNDLE or DIALOGUE or QUALITY or os.getenv("COURSES_LATENCY_DRY")):
    raise ValueError("Matrix requires separate comparison isolation")
if QUALITY and (not DIALOGUE or CAMPAIGN not in ("quality1-A", "quality1-D", "quality2-A", "quality2-D")):
    raise ValueError("Quality requires its own dialogue campaign")
if DIALOGUE and (not DIAG or not COMPARE or RESUME or BUNDLE or os.getenv("COURSES_LATENCY_DRY")):
    raise ValueError("Dialogue requires separate comparison isolation")
if BUNDLE and (not COMPARE or RESUME):
    raise ValueError("Bundle requires its own comparison isolation")
if RESUME and not COMPARE:
    raise ValueError("Resume requires comparison isolation")
if COMPARE and not DIAG:
    raise ValueError("Comparison requires diagnostic isolation")
if DIAG and os.getenv("COURSES_LATENCY_DRY"):
    raise ValueError("Diagnostic and dry modes cannot be combined")
if DIAG:
    from uuid import UUID
    owner = os.environ.get("COURSES_DIAG_OWNER")
    if not owner or str(UUID(owner)) != owner:
        raise ValueError("Diagnostic owner required")
BASE = Path.home() / ".local/share/persea-tts-pilot/ll5" / (
    (("quality2" if os.getenv("COURSES_QUALITY_TAIL") == "1" else "quality1") if QUALITY else CAMPAIGN if MATRIX else CAMPAIGN if DIALOGUE else "block5" if BUNDLE else "block4-resume" if RESUME else "block4") if COMPARE else "block3" if DIAG else DRY_DIR if os.getenv("COURSES_LATENCY_DRY") == "1" else "block1")
if MATRIX3:
    BASE = BASE.parent / "matrix3-r1"
WORK = BASE / ("memory/derived-" + CAMPAIGN if QUALITY else "memory/derived")
if os.getenv("COURSES_LATENCY_NATIVE_MEMORY") == "1":
    expected = BASE / "native-pg/credentials.json"
    if (not (DIAG or (os.getenv("COURSES_LATENCY_DRY") == "1" and DRY_DIR == "dry2")) or
        Path(os.environ.get("COURSES_LATENCY_NATIVE_DSN_FILE", "")).resolve() != expected):
        raise ValueError("Native Memory is restricted to the isolated dry2 probe")


def prepare():
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    (BASE / "memory").mkdir(exist_ok=True, mode=0o700)
    WORK.mkdir(parents=True, exist_ok=True, mode=0o700)
    files = {
        "start.sh": ROOT / "scripts/course-memory/start.sh",
        "serve.py": ROOT / "scripts/course-memory/serve.py",
        "hindsight_run.py": ROOT / "scripts/course-memory/hindsight_run.py",
        "proxy.py": ROOT / "scripts/course-pilot/tts-memory.py",
    }
    for name, src in files.items():
        text = src.read_text()
        for old, new in [
            ("persea-tts", "persea-latency5"), ("19639", "19939"),
            ("19640", "19940"), ("19641", "19941"),
            ("18642", "19942"), ("18643", "19943"),
            ("18644", "19944"), ("18645", "19945"),
            ("10.235.249.0/28", "10.235.251.0/28"),
            ('cd "$(dirname "$0")/../.."', 'cd "${COURSES_LATENCY_ROOT:?}"'),
            ('scripts/course-memory/hindsight_run.py', str(WORK / "hindsight_run.py")),
            ('scripts/course-memory/serve.py', str(WORK / "serve.py")),
            ('stack=persea-mv', 'stack=persea-latency5'),
        ]:
            text = text.replace(old, new)
        if name == "serve.py":
            text = text.replace('root / (name + ".log")).open("a")', 'Path(os.devnull)).open("a")')
        if os.getenv("COURSES_LATENCY_DRY") == "1":
            text = text.replace("persea-latency5", "persea-latency5-dry")
        if DIAG:
            matrix_name = "matrix3-r1" if MATRIX3 else CAMPAIGN
            text = text.replace("persea-latency5", ("persea-latency5-" + matrix_name if MATRIX else "persea-latency5-" + CAMPAIGN if DIALOGUE else "persea-latency5-diag5" if BUNDLE else "persea-latency5-diag4r" if RESUME else "persea-latency5-diag4") if COMPARE else "persea-latency5-diag3")
            if MATRIX3:
                from matrix_lifecycle import MATRIX3_SUBNET
            text = text.replace("10.235.251.0/28", ((MATRIX3_SUBNET if MATRIX3 else "10.236.17.0/28") if MATRIX else DIALOGUE_SUBNET[CAMPAIGN] if DIALOGUE else "10.236.3.0/28" if BUNDLE else "10.236.1.0/28" if RESUME else "10.236.0.0/28") if COMPARE else "10.235.255.0/28")
        if name == "serve.py" and os.getenv("COURSES_LATENCY_NATIVE_MEMORY") == "1":
            text = text.replace("def url(kind):", """def url(kind):
    if kind in ("memory", "user-profile"):
        native = json.loads(Path(os.environ["COURSES_LATENCY_NATIVE_DSN_FILE"]).read_text())
        return native[kind]""")
        if name == "proxy.py" and DRY_DIR == "dry2" and os.getenv("COURSES_LATENCY_DRY") == "1":
            text = (ROOT / "scripts/course-pilot/latency_fake_proxy.py").read_text()
        if name == "start.sh":
            if COMPARE:
                text = text.replace('export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1',
                    'export PYTHONPATH="$COURSES_LATENCY_ROOT/scripts/course-pilot/hindsight_observer:$PWD" PYTHONDONTWRITEBYTECODE=1')
            text = text.replace("docker run -d", "docker run --pull=never -d")
            if DIAG:
                text = text.replace("docker run --pull=never -d",
                    'docker run --pull=never --label "persea.diag=${COURSES_DIAG_OWNER:?}" -d')
                text = text.replace("docker network create --subnet",
                    'docker network create --label "persea.diag=${COURSES_DIAG_OWNER:?}" --subnet')
            if os.getenv("COURSES_LATENCY_DRY") == "1":
                text = text.replace("docker network create --subnet", "docker network create --internal --subnet")
                text = text.replace("-p 127.0.0.1:${db_port}:5432 ", "")
                if DRY_DIR == "dry2":
                    text = text.replace("10.235.251.0/28", "10.235.252.0/28")
                    text = text.replace("docker network create --internal --subnet",
                        'docker network create --internal --label "persea.probe=${COURSES_PROBE_OWNER:?}" --subnet')
                    text = text.replace("docker run --pull=never -d",
                        'docker run --pull=never --label "persea.probe=${COURSES_PROBE_OWNER:?}" -d')
                    image = (ROOT / "compose.yaml").read_text().split("  hindsight:\n", 1)[1].split("    depends_on:", 1)[0].split("image: ")[1].splitlines()[0]
                    network_line = next(line for line in text.splitlines() if line.startswith('docker network inspect '))
                    stub = f'''
PROBE_TOKEN="$(cat "$D/proxy")" docker run --pull=never --rm -d --name persea-latency5-dry-stub \\
  --network "${{stack}}-net" --label "persea.probe=${{COURSES_PROBE_OWNER:?}}" \\
  -e PROBE_TOKEN -e COURSES_PROBE_CONTAINER=1 -e COURSES_LATENCY_DRY=1 -e COURSES_LATENCY_DRY_DIR=dry2 \\
  -v "$COURSES_LATENCY_ROOT/scripts/course-pilot/latency_fake_proxy.py:/stub.py:ro" \\
  --entrypoint /app/api/.venv/bin/python "{image}" /stub.py >/dev/null
'''
                    text = text.replace(network_line, network_line + stub)
        if name == "hindsight_run.py":
            text = text.replace('"docker",', '"docker",')  # image is already pinned
            text = text.replace('    "run",', '    "run", "--pull=never",')
            if DIAG:
                text = text.replace('"run", "--pull=never",',
                    '"run", "--pull=never", "--label", "persea.diag=" + os.environ["COURSES_DIAG_OWNER"],')
            if os.getenv("COURSES_LATENCY_DRY") == "1":
                text = text.replace('    "-p",', '').replace(
                    '    "127.0.0.1:19941:8888" if isolated else "127.0.0.1:18641:8888",', '')
                if DRY_DIR == "dry2":
                    text = text.replace('"run", "--pull=never",',
                        '"run", "--pull=never", "--label", "persea.probe=" + os.environ["COURSES_PROBE_OWNER"],')
                    text = text.replace("http://host.docker.internal:19940/v1",
                                        "http://persea-latency5-dry-stub:19940/v1")
        (WORK / name).write_text(text)
    venv = BASE / "memory/venv"
    if not venv.exists():
        venv.symlink_to(Path.home() / ".local/share/persea-tts-pilot/memory/venv", target_is_directory=True)


def start():
    if MATRIX3:
        from matrix_lifecycle import verify_docker_subnet
        verify_docker_subnet()
    if MATRIX:
        from latency_matrix_guard import stage_scope, tail_stage_scope
        scope = tail_stage_scope if MATRIX3 else stage_scope
        arm = os.environ.get("COURSES_MATRIX_ARM")
        if arm not in ("A", "D") or BASE != Path(os.environ["COURSES_TTS_DIRECTORY"]):
            raise ValueError("Invalid matrix runtime")
        scope(BASE, int(os.environ["COURSES_MATRIX_BLOCK"]), int(os.environ["COURSES_MATRIX_STAGE"]),
                    arm, approval=os.environ["COURSES_MATRIX_APPROVAL_SHA"])
    if not os.environ.get("COURSES_ROUTER_ENV"):
        raise ValueError("Private router configuration required")
    env = dict(os.environ, COURSES_LATENCY_ROOT=str(ROOT),
               COURSES_TTS_DIRECTORY=str(BASE), COURSES_TTS_ISOLATED="1",
               COURSES_TTS_PILOT="synthetic", MEMORY_COURSE_PARALLEL_READ=os.environ.get("COURSES_LATENCY_MEMORY_PARALLEL", "1"), COURSES_TIMINGS="1",
               COURSES_COMPANION_CONFIG=str(BASE / "memory/client.json"),
               PYTHONPATH=str(ROOT) + os.pathsep + str(ROOT / "scripts/course-memory"))
    for port in range(19939, 19946):
        import socket
        if os.getenv("COURSES_LATENCY_DRY") == "1" and port in (19939, 19941):
            continue  # local bridges own these ports only in the internal-network dry run
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    prefix = ("persea-latency5-" + ("matrix3-r1" if MATRIX3 else CAMPAIGN) if MATRIX else "persea-latency5-" + CAMPAIGN if DIALOGUE else "persea-latency5-diag5" if BUNDLE else "persea-latency5-diag4r" if RESUME else "persea-latency5-diag4") if COMPARE else "persea-latency5-diag3" if DIAG else "persea-latency5-dry" if os.getenv("COURSES_LATENCY_DRY") == "1" else "persea-latency5"
    names = [prefix + "-pg", prefix + "-hs", prefix + "-net"]
    if DRY_DIR == "dry2" and os.getenv("COURSES_LATENCY_DRY") == "1":
        names.append(prefix + "-stub")
    for name in names:
        if subprocess.run(["docker", "inspect", name], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            raise ValueError("Existing Docker resource; inspect it before restarting")
    bridge = None
    if os.getenv("COURSES_LATENCY_DRY") == "1":
        bridge = subprocess.Popen([sys.executable, str(ROOT / "scripts/course-pilot/latency_bridge.py")],
                                  env=env, cwd=ROOT)
    proxy = subprocess.Popen([str(ROOT / ".venv/bin/python"), str(WORK / "proxy.py")],
                             env=env, cwd=ROOT, stdout=subprocess.PIPE if COMPARE else None, text=True)
    if COMPARE:
        import re
        import threading
        def observe_embeddings():
            target = BASE / "embedding-timings"
            with target.open("a") as out:
                for line in proxy.stdout:
                    match = re.fullmatch(r"upstream_ms /v1/embeddings ([0-9]+)\s*", line)
                    if match:
                        print(time.monotonic_ns(), int(match[1]), file=out, flush=True)
        import time
        threading.Thread(target=observe_embeddings, daemon=True).start()
    try:
        import time, socket
        for _ in range(100):
            if proxy.poll() is not None:
                raise RuntimeError("Proxy stopped")
            try:
                with socket.create_connection(("127.0.0.1", 19940), timeout=.1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("Proxy startup timeout")
        service_env = env.copy()
        service_env.pop("COURSES_ROUTER_ENV", None)
        subprocess.run(["bash", str(WORK / "start.sh")], cwd=ROOT, env=service_env, check=True)
    finally:
        proxy.terminate()
        proxy.wait(timeout=10)
        if bridge:
            bridge.terminate()
            bridge.wait(timeout=10)


def prepare_matrix3_only():
    """Prepare derived launch files for the registered runtime, never start it."""
    from coordinator import digest
    from matrix_provision import directory, read

    if (not MATRIX3 or CAMPAIGN != "matrix3" or
        os.environ.get("COURSES_TTS_DIRECTORY") != str(BASE)):
        raise ValueError("Matrix3 preparation requires its canonical directory")
    directory(BASE)
    from matrix_lifecycle import verify_docker_subnet
    verify_docker_subnet()
    directory(BASE / "memory")
    marker = read(BASE / "runtime-preparing.json")
    manifest = read(BASE / "matrix-manifest.json")
    plan = read(BASE / "plan.json")
    if (manifest.get("schema") != 3 or manifest.get("campaign") != "matrix3"
        or plan.get("schema") != 3 or plan.get("campaign") != "matrix3"
        or manifest.get("generation") != "r1" or plan.get("generation") != "r1"
        or manifest.get("planSha") != plan.get("sha")
        or marker != {"registrationSha": digest(manifest)}
        or os.path.lexists(BASE / "runtime-ready.json") or os.path.lexists(WORK)):
        raise ValueError("Matrix3 runtime preparation binding changed")
    prepare()
    for name in ("start.sh", "serve.py", "hindsight_run.py", "proxy.py"):
        (WORK / name).chmod(0o600)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--start", action="store_true")
    p.add_argument("--allow-paid", action="store_true")
    p.add_argument("--prepare-only", action="store_true")
    args = p.parse_args()
    if args.prepare_only:
        if args.start or args.allow_paid:
            p.error("Preparation cannot start services")
        prepare_matrix3_only()
        print("Prepared Matrix3 launch files; no services started")
        sys.exit(0)
    if MATRIX3:
        if not args.start or not args.allow_paid:
            p.error("Matrix3 requires an approved stage and explicit paid authorization")
        # Start only the sealed, pre-generated runtime; never rewrite it here.
        from latency_matrix_guard import tail_stage_scope
        arm = os.environ.get("COURSES_MATRIX_ARM")
        if arm not in ("A", "D") or Path(os.environ["COURSES_TTS_DIRECTORY"]) != BASE:
            p.error("Invalid Matrix3 stage")
        tail_stage_scope(BASE, int(os.environ["COURSES_MATRIX_BLOCK"]),
                         int(os.environ["COURSES_MATRIX_STAGE"]), arm,
                         approval=os.environ["COURSES_MATRIX_APPROVAL_SHA"])
        from coordinator import digest
        from matrix_lifecycle import verify_runtime
        from matrix_provision import read
        from matrix_tail import runtime_binding
        plan = read(BASE / "plan.json")
        seal = read(BASE / ("approval-" + os.environ["COURSES_MATRIX_BLOCK"] + ".json"))
        runtime = read(BASE / "runtime-manifest.json")
        if digest(seal) != os.environ["COURSES_MATRIX_APPROVAL_SHA"] or runtime_binding(plan, runtime) != seal.get("runtimeSha"):
            raise ValueError("Matrix3 prepared runtime changed")
        verify_runtime(BASE, runtime["runtimeReadySha"], runtime["runtimeFiles"])
    if args.start and not args.allow_paid:
        p.error("Explicit paid authorization required")
    if not MATRIX3:
        prepare()
    if args.start:
        start()
    else:
        print("Prepared isolated memory launch files; no services started")
