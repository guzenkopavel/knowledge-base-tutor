"""Verified provider code and macOS process confinement for Mastery."""
import fcntl
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

REVISION = "37d9d984683e014a17c01751baf391dbe2933eec"


def installation():
    return Path(os.environ.get("COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor")).resolve()


def _verify(path, expected):
    actual = {str(p.relative_to(path)): p for p in path.rglob("*") if p.is_file()}
    if actual.keys() != expected.keys() or any(p.is_symlink() for p in path.rglob("*")):
        raise RuntimeError("provider_code_modified")
    for name, p in actual.items():
        raw = p.read_bytes()
        blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if blob != expected[name]:
            raise RuntimeError("provider_code_modified")


def verified_source(home):
    """Export only tracked runtime code. Verify every cached file against Git."""
    root = installation()
    parent = Path(home).resolve() / ".provider-code"
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = parent / (REVISION + "-runtime")
    with (parent / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        def git(*args):
            return subprocess.run(["git", "-C", str(root / "src"), *args],
                                  capture_output=True, check=True).stdout

        paths = ("deeptutor", "deeptutor_cli", "pyproject.toml", "scripts/build_modules.py")
        listing = git("ls-tree", "-r", "-z", REVISION, "--", *paths)
        expected = {}
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            info, name = entry.split(b"\t", 1)
            mode, kind, sha = info.decode().split()
            if kind != "blob" or mode not in ("100644", "100755"):
                raise RuntimeError("unsupported_provider_file")
            expected[name.decode()] = sha
        if not target.exists():
            tmp = Path(tempfile.mkdtemp(dir=parent))
            try:
                archive = git("archive", "--format=tar", REVISION, *paths)
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    tar.extractall(tmp, filter="data")
                _verify(tmp, expected)
                for path in sorted(tmp.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                    path.chmod(0o555 if path.is_dir() else 0o444)
                tmp.chmod(0o555)
                os.rename(tmp, target)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp, ignore_errors=True)
        _verify(target, expected)
    return target


def command(argv, *, home, root, source, server_port, gateway_port, script, tool_port=None):
    executable = shutil.which("sandbox-exec")
    if not executable or os.uname().sysname != "Darwin":
        raise RuntimeError("mastery_sandbox_unavailable")
    home, root, source, script = (Path(p).resolve() for p in (home, root, source, script))
    python = (root / "venv/bin/python").resolve()
    quote = lambda s: json.dumps(str(s))
    allowed = {home, root / "venv", python.parent.parent, source, Path("/System"),
               Path("/usr"), Path("/bin"), Path("/sbin"), Path("/dev"),
               Path("/private/etc"), Path("/Library/Frameworks")}
    ancestors = {p for target in (*allowed, script) for p in target.parents}
    reads = " ".join("(subpath " + quote(p) + ")" for p in sorted(allowed))
    literals = " ".join("(literal " + quote(p) + ")" for p in sorted(ancestors | {script}))
    network = ""
    if server_port:
        network += f'(allow network-bind (local ip "localhost:{server_port}"))\n'
        network += f'(allow network-inbound (local ip "localhost:{server_port}"))\n'
        network += f'(allow network-outbound (remote ip "localhost:{server_port}"))\n'
    if gateway_port:
        network += f'(allow network-outbound (remote ip "localhost:{gateway_port}"))\n'
    if tool_port:
        network += f'(allow network-outbound (remote ip "localhost:{tool_port}"))\n'
    profile = f"""(version 1)
(allow default)
(deny file-read*)
(allow file-read-metadata)
(allow file-read* {reads} {literals})
(deny file-write*)
(allow file-write* (subpath {quote(home)}) (literal "/dev/null"))
(deny process-exec)
(allow process-exec (literal {quote(python)}) (literal {quote(root / "venv/bin/python")}))
(deny network*)
{network}
"""
    return [executable, "-p", profile, *argv]
