"""Run the existing local course listener with only its own service grant."""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path

from .database import lab_instance, lab_root


def configure(env, port=19562):
    env.update(
        COURSES_VOICE_SECRET=hmac.digest(
            env["COURSES_SERVER_A"].encode(),
            b"persea-learning-lab/course-voice",
            "sha256",
        ).hex(),
        COURSES_VOICE_PORT=str(port),
        COURSES_VOICE_URL=f"ws://127.0.0.1:{port}/course.v1",
        VOICE_INPUT_PORT=str(port + 2),
        COURSES_LIVE_DIALOGUE="1",
    )
    return env


def run(instance, origin, port):
    root = lab_root()
    home = (root / lab_instance(instance, os.environ)).resolve()
    if home.parent != root.resolve():
        raise ValueError("Expected a learning lab instance")
    data = json.loads((home / "private.json").read_text())
    env = configure({"COURSES_SERVER_A": data["a"]}, port)
    del env["COURSES_SERVER_A"]
    for k in ["HOME", "PATH", "TMPDIR", "LANG", "COURSE_VOICE_TIMINGS"]:
        if k in os.environ:
            env[k] = os.environ[k]
    env.update(
        COURSES_ORIGIN=origin,
        UV_OFFLINE="1",
        WHISPER_MLX_MODEL=str(Path(".venv/cv-base").resolve()),
    )
    for file, digest in {
        ".venv/cv-base/config.json": "737220a6d958b3ad48e78f840fa991556266983c84ea2ca40e413389c62e4c2f",
        ".venv/cv-base/weights.npz": "2f57d5f3ef473054c638961f90716f4ee415e8108de81313eccb2c5fd62eff0b",
        ".venv/cv-speaker/voice.onnx": "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5",
    }.items():
        with open(file, "rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise RuntimeError("Invalid speech model")
    os.umask(0o077)
    os.execve("/bin/bash", ["bash", "scripts/course-voice/start.sh"], env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", default="demo")
    parser.add_argument("--origin", default="http://127.0.0.1:19550")
    parser.add_argument("--port", default=19562, type=int)
    args = parser.parse_args()
    run(args.instance, args.origin, args.port)
