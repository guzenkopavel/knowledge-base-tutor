"""Pinned, offline DeepTutor authoring adapter. No access to any existing tutor HOME."""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import wire

PIN = "37d9d984683e014a17c01751baf391dbe2933eec"
POLICY = "deeptutor.local.v1"


class AuthoringError(Exception):
    """Public diagnostics never include raw input, environment or parser output."""


@dataclass(frozen=True)
class Input:
    ref: dict
    data: bytes
    kind: str = "document"
    extension: str = ".md"
    query: str = ""


def _checkout(root):
    root = Path(
        root
        or os.environ.get(
            "COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"
        )
    ).resolve()
    source = root / "src"
    python = root / "venv/bin/python"
    if not python.is_file() or not (source / "deeptutor").is_dir():
        raise AuthoringError("checkout_unavailable")

    def git(*args):
        return (
            subprocess.check_output(
                ["git", "-C", str(source), *args],
                env={
                    "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
                    "GIT_OPTIONAL_LOCKS": "0",
                },
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            .decode()
            .strip()
        )

    if git("rev-parse", "HEAD") != PIN or git(
        "status", "--porcelain", "--", "deeptutor"
    ):
        raise AuthoringError("checkout_mismatch")
    return python, source


def _sandbox(home, python, source):
    # Restrict user data to interpreter files, DeepTutor's package and the new
    # working directory. The child has no networking, additional processes or
    # write access to the user's checkout, credentials, caches or product DBs.
    binary = python.resolve()
    venv = python.parents[1]
    base = binary.parents[1]
    cfg = (venv / "pyvenv.cfg").read_text().splitlines()
    logical = Path(
        next(v.partition("=")[2].strip() for v in cfg if v.startswith("home ="))
    ).parent
    if logical.resolve() != base:
        raise AuthoringError("interpreter_mismatch")
    quote = lambda path: json.dumps(str(path), ensure_ascii=False)
    if not Path("/usr/bin/sandbox-exec").is_file():
        raise AuthoringError("isolation_unavailable")
    profile = f"""(version 1)
(allow default)
(deny network*)
(deny process-fork)
(deny file-write*)
(deny file-read-data (subpath "/Users") (subpath "/Volumes") (subpath "/private/var") (subpath "/private/tmp"))
(allow file-read-data (subpath {quote(home)}) (subpath {quote(base)}) (literal {quote(logical)})
  (subpath {quote(venv)}) (literal {quote(source)}) (subpath {quote(source / "deeptutor")}))
(allow file-write* (subpath {quote(home)}) (literal "/dev/null"))
"""
    return [
        "/usr/bin/sandbox-exec",
        "-p",
        profile,
        str(python),
        "-IB",
        "bridge.py",
        str(source),
    ]


def parse(inputs, *, root=None, temp_parent=None, timeout=45):
    """Internal boundary for already authorized inputs. Never accept host paths from data."""
    if (
        not 1 <= len(inputs) <= 100
        or sum(len(item.data) for item in inputs) > 8 * 1024**2
    ):
        raise AuthoringError("input_limit")
    try:
        python, source = _checkout(root)
        with TemporaryDirectory(prefix="library-dt-", dir=temp_parent) as path:
            home = Path(path).resolve()
            (home / "raw").mkdir()
            data = home / "data/system"
            data.mkdir(parents=True)
            (data / "modules.json").write_text(
                '{"schema_version":1,"enabled":{"memory":false}}'
            )
            shutil.copyfile(Path(__file__).with_name("bridge.py"), home / "bridge.py")
            rows = []
            for i, item in enumerate(inputs):
                if item.kind not in {
                    "document",
                    "book",
                    "mark",
                } or item.extension not in {".md", ".txt", ".pdf", ".docx"}:
                    raise AuthoringError("unsupported_input")
                if not wire.validator("Ref").is_valid(item.ref):
                    raise AuthoringError("invalid_reference")
                name = f"source-{i}{item.extension}"
                (home / "raw" / name).write_bytes(item.data)
                rows.append(
                    {
                        "name": name,
                        "kind": item.kind,
                        "ref": item.ref,
                        "query": item.query,
                    }
                )
            (home / "inputs.json").write_text(json.dumps(rows))
            env = {
                "HOME": str(home),
                "DEEPTUTOR_HOME": str(home),
                "TMPDIR": str(home),
                "PATH": "/usr/bin:/bin",
                "LANG": "en_US.UTF-8",
            }
            subprocess.run(
                _sandbox(home, python, source),
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=True,
            )
            artifact = home / "results.json"
            if not artifact.is_file() or artifact.stat().st_size > 8 * 1024**2:
                raise AuthoringError("invalid_output")
            results = json.loads(artifact.read_text())
            for row in results:
                if row["ref"] not in [item.ref for item in inputs]:
                    raise AuthoringError("source_mismatch")
                row["origin"] = f"deeptutor:{PIN}:{row['fragmentId']}"
            return results
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise AuthoringError("authoring_failed") from None
