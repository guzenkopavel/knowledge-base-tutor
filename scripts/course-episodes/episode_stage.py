"""Deterministic, offline-only staging of the existing operator harness."""
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[2]
LL = Path.home() / ".local/share/persea-tts-pilot/ll5"
CAMPAIGN = "at03-episode2"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stage_path():
    return LL / ("episode-harness-" + CAMPAIGN)


def files(root, suffixes):
    result = {}
    if root.resolve(strict=True) != root:
        raise ValueError("unsafe_source_root")
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts:
            continue
        if path.is_symlink():
            raise ValueError("source_link")
        if path.is_file() and path.suffix in suffixes:
            result[str(path.relative_to(root))] = path.read_bytes()
    return result


def inventory(items):
    return {k: sha(v) for k, v in sorted(items.items())}


def episode_hash():
    from episode_source import digest
    return digest(inventory(files(ROOT / "scripts/course-episodes", {".py", ".ts", ".json"})))


def exact(text, old, new, count=1):
    if text.count(old) != count:
        raise ValueError("unexpected_source_preimage")
    return text.replace(old, new)


def method(text, cls, name, body):
    tree = ast.parse(text)
    owner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    fn = next(n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == name)
    lines = text.splitlines(keepends=True)
    start, end = fn.body[0].lineno - 1, fn.end_lineno
    lines[start:end] = ["        " + body + "\n"]
    return "".join(lines)


def disable_legacy_main(text):
    tree = ast.parse(text)
    pos = 0
    for i, node in enumerate(tree.body):
        if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            pos = node.end_lineno
        elif isinstance(node, ast.ImportFrom) and node.module == "__future__":
            pos = node.end_lineno
        else:
            break
    lines = text.splitlines(keepends=True)
    lines.insert(pos, 'if __name__ == "__main__":\n    raise SystemExit("legacy_entrypoint_disabled")\n')
    return "".join(lines)


def render(root=ROOT):
    original = files(root / "scripts/course-pilot", {".py", ".sh"})
    required = {"latency_block.py", "latency_memory.py", "latency_campaign.py", "latency-stack.sh",
                "latency_voice2.py", "voice_memory_runner.py", "latency_voice_ops.py",
                "latency_voice_prepare.py", "latency_voice_binding.py"}
    if not required <= set(original):
        raise ValueError("missing_harness_source")
    out = {}
    transformed = (required - {"latency_block.py"}) | {"latency_diag_client.py"}
    for name, content in original.items():
        text = content.decode()
        if name in transformed:
            text = text.replace("voice-memory5", CAMPAIGN)
            text = text.replace("from latency_voice5 import", "from episode_source import")
        if name in ("latency_block.py", "latency_memory.py"):
            text = exact(text, "ROOT = Path(__file__).resolve().parents[2]", "ROOT = Path(" + repr(str(root)) + ")")
        if name == "latency_memory.py":
            text = exact(text, '"at03-episode2-A": "10.236.21.0/28", "at03-episode2-D": "10.236.22.0/28"',
                         '"at03-episode2-A": "10.236.27.0/28", "at03-episode2-D": "10.236.28.0/28"')
            text = exact(text, "CAMPAIGN = campaign()", 'CAMPAIGN = campaign()\nif CAMPAIGN not in ("at03-episode2-A", "at03-episode2-D"):\n    raise ValueError("wrong_episode")')
            text = exact(text, "    args = p.parse_args()\n    prepare()",
                         "    args = p.parse_args()\n    from episode_operator import runtime_guard\n"
                         "    runtime_guard()\n    prepare()")
        if name == "latency-stack.sh":
            text = exact(text, "set -euo pipefail", '''set -euo pipefail
: "${COURSES_EPISODE_HARNESS:?}" "${COURSE_EPISODE_ID:?}"
[[ "$COURSE_EPISODE_ID" == at03-episode2 && "${COURSES_DIALOGUE_CAMPAIGN:-}" == "at03-episode2-${2:-}" ]] || exit 2''')
            text = exact(text, 'root="$COURSES_LATENCY_ROOT"',
                         '"$COURSES_LATENCY_ROOT/.venv/bin/python" -B -c \'import os,sys; '
                         'sys.path.insert(0,os.environ["COURSES_LATENCY_ROOT"]+"/scripts/course-episodes"); '
                         'from episode_operator import runtime_guard; runtime_guard()\'\nroot="$COURSES_LATENCY_ROOT"')
            text = text.replace("$root/scripts/course-pilot/", "$COURSES_EPISODE_HARNESS/scripts/course-pilot/")
        if name == "voice_memory_runner.py":
            text = exact(text, "grader=2,memory=128", "grader=6,memory=256")
            text = exact(text, """                ops.stop()
                ops.assert_stopped()
                ops.reconcile()
                ops.assert_reconciled_and_within_caps(cfg)
""", """                stop_error=None
                try: ops.stop()
                except BaseException as exc: stop_error=exc
                if stop_error is not None:
                    from episode_operator import prove_stopped
                    prove_stopped(ops)
                ops.assert_stopped()
                ops.reconcile()
                ops.assert_reconciled_and_within_caps(cfg)
                if stop_error is not None: raise stop_error
""")
        if name == "latency_voice_prepare.py":
            text = exact(text, "tutor=76,grader=4,memory=256", "tutor=76,grader=12,memory=512")
        if name in ("latency_voice_prepare.py", "latency_voice_ops.py"):
            text = text.replace('range(1,5)', 'range(1,6)')
        if name == "latency_voice_ops.py":
            text = exact(text, 'env.update(COURSES_LATENCY_ROOT=str(ROOT)',
                         'env.update(COURSES_EPISODE_HARNESS=os.environ["COURSES_EPISODE_HARNESS"],\n'
                         '            COURSE_EPISODE_ID="at03-episode2",\n'
                         '            COURSE_EPISODE_SEAL=self.approval, LATENCY_ARM=arm,\n'
                         '            PYTHONPATH=os.pathsep.join((str(Path(os.environ["COURSES_EPISODE_HARNESS"])/"scripts/course-pilot"), str(ROOT/"scripts/course-episodes"), str(ROOT))),\n'
                         '            COURSES_LATENCY_ROOT=str(ROOT)')
            for filename in ("latency_memory.py", "latency-stack.sh"):
                text = exact(text, 'ROOT/"scripts/course-pilot/' + filename + '"',
                             'Path(os.environ["COURSES_EPISODE_HARNESS"])/"scripts/course-pilot/' + filename + '"')
            if "from episode_source import cleanup_voice_pg" not in text:
                raise ValueError("missing_owned_cleanup")
            text = exact(text, """        if self.phase=="A":
            if self.continuation is not None or list(self.base.glob("*.start")):
                raise ValueError("Campaign already consumed")
        else:
            self.expected_snapshot,self.used=continuation_state(
                self.base,self.continuation,plan["sha"],self.snapshot())
""", """        from episode_operator import arm_state
        self.expected_snapshot,self.used=arm_state(self.base,self.phase,self.continuation,
            plan,self.snapshot(),self.approval)
""")
            text = method(text, "Ops", "claim_run",
                          'from episode_operator import claim_run; claim_run(self,sha_value,cfg)')
            text = method(text, "Ops", "finish_arm",
                          'from episode_operator import finish_arm; finish_arm(self,plan_sha,result)')
            text = method(text, "Ops", "browser", "from episode_operator import browser; return browser(self, arm, row, slots, caps)")
            text = method(text, "Ops", "verify_browser", "from episode_operator import validate_browser; return validate_browser(raw)")
            text = method(text, "Ops", "wait_background",
                          'from latency_window_evidence import wait_background, wait_quiescent; '
                          'result=(wait_background if self.browser_proven else wait_quiescent)'
                          '(self.credentials["memory"],subject); self.drained=True; return result')
        if name.endswith(".py") and name not in ("latency_memory.py", "latency_arms.py", "latency_serve.py"):
            text = disable_legacy_main(text)
        elif name.endswith(".sh") and name != "latency-stack.sh":
            first, _, rest = text.partition("\n")
            text = first + "\nexit 2\n" + rest
        out[name] = text.encode()
    manifest = dict(format=1, root=str(root), campaign=CAMPAIGN,
                    inputs=inventory(original), outputs=inventory(out))
    return out, manifest


def manifest_bytes(manifest):
    return (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode()


def preview(root=ROOT):
    _, manifest = render(root)
    return sha(manifest_bytes(manifest))


def build_stage(dest, root, approved_sha):
    dest = Path(dest)
    if dest.exists() or dest.is_symlink() or dest.parent.resolve(strict=True) != dest.parent:
        raise ValueError("unsafe_stage_destination")
    parent = dest.parent.stat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError("unsafe_stage_parent")
    out, manifest = render(Path(root))
    raw = manifest_bytes(manifest)
    if not isinstance(approved_sha, str) or sha(raw) != approved_sha:
        raise ValueError("stage_approval_mismatch")
    temp = Path(tempfile.mkdtemp(prefix=".episode-stage-", dir=dest.parent))
    try:
        folder = temp / "scripts/course-pilot"
        folder.mkdir(parents=True, mode=0o700)
        (temp / "scripts").chmod(0o700)
        for name, content in out.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_bytes(content)
            path.chmod(0o600)
        (temp / "stage.json").write_bytes(raw)
        (temp / "stage.json").chmod(0o600)
        verify_stage(temp, root, approved_sha)
        temp.rename(dest)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    return dest


def verify_stage(dest, root, approved_sha):
    from episode_operator import private
    dest = Path(dest)
    st = dest.lstat()
    if (dest.resolve(strict=True) != dest or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise ValueError("unsafe_stage")
    raw = private(dest / "stage.json")
    if sha(raw) != approved_sha:
        raise ValueError("stage_manifest_changed")
    expected, manifest = render(Path(root))
    if raw != manifest_bytes(manifest):
        raise ValueError("stage_source_changed")
    actual = files(dest / "scripts/course-pilot", {".py", ".sh"})
    if inventory(actual) != inventory(expected):
        raise ValueError("stage_files_changed")
    expected_paths = {"stage.json", "scripts", "scripts/course-pilot"}
    for name in expected:
        rel = Path("scripts/course-pilot") / name
        expected_paths.add(str(rel))
        expected_paths.update(str(p) for p in rel.parents if str(p) != ".")
    actual_paths = {str(p.relative_to(dest)) for p in dest.rglob("*")}
    if actual_paths != expected_paths:
        raise ValueError("unexpected_stage_path")
    for path in dest.rglob("*"):
        st = path.lstat()
        if (stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
                or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode))
                or stat.S_ISREG(st.st_mode) and st.st_nlink != 1):
            raise ValueError("unsafe_stage_file")
    return True
