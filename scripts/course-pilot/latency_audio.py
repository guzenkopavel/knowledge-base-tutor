"""Validate synthetic one-word playback using local ASR and sustained PCM energy."""
import base64
import hashlib
import json
import math
import os
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import uuid
import wave
from pathlib import Path

import numpy as np


TURBO_DIR = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/persea-tts-pilot/ll5/lexical-study"
TURBO_REVISION = "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb"
TURBO_FILES = {
    "config.json": (268, "b34fc29e4e11e0a25e812775dd67f4dd16fc2c8eb43d28ae25ff7d660ecb6379"),
    "weights.safetensors": (1613977612, "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6"),
}


def _private_turbo_file(path):
    if path.resolve(strict=True) != path:
        raise ValueError("Symlink in local model")
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
            or st.st_nlink != 1):
        raise ValueError("Private local model file required")
    return st


def _signature(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_uid, st.st_mode]


def _turbo_signatures():
    folder = TURBO_DIR
    if folder.resolve(strict=True) != folder:
        raise ValueError("Symlink in model directory")
    st = folder.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Private model directory required")
    signatures = {}
    for name in (*TURBO_FILES, "provenance.json"):
        st = _private_turbo_file(folder / name)
        if name in TURBO_FILES and st.st_size != TURBO_FILES[name][0]:
            raise ValueError("Unexpected model size")
        if name == "provenance.json" and st.st_size > 16384:
            raise ValueError("Invalid model provenance size")
        signatures[name] = _signature(st)
    return signatures


def attest_turbo():
    """Run explicitly before the measured series. Never called by verify()."""
    signatures = _turbo_signatures()
    provenance = json.loads((TURBO_DIR / "provenance.json").read_text())
    if (provenance.get("repo") != "mlx-community/whisper-large-v3-turbo"
            or provenance.get("revision") != TURBO_REVISION):
        raise ValueError("Unexpected model provenance")
    for name, (size, expected) in TURBO_FILES.items():
        entry = provenance["files"][name]
        if entry.get("bytes") != size or entry.get("sha256") != expected:
            raise ValueError("Unexpected model manifest")
        if name == "weights.safetensors" and entry.get("officialLfsSha256") != expected:
            raise ValueError("Unexpected model LFS digest")
        fd = os.open(TURBO_DIR / name, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if _signature(os.fstat(stream.fileno())) != signatures[name]:
                raise ValueError("Model changed during verification")
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            if digest.hexdigest() != expected:
                raise ValueError("Unexpected model digest")
    if _turbo_signatures() != signatures:
        raise ValueError("Model changed during verification")
    data = {"schema": 1, "revision": TURBO_REVISION, "files": TURBO_FILES, "signatures": signatures}
    fd, temp = tempfile.mkstemp(prefix=".model-attestation-", dir=TURBO_DIR)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, TURBO_DIR / "model-attestation.json")
    finally:
        Path(temp).unlink(missing_ok=True)


def selected_model():
    mode = os.getenv("COURSE_PILOT_ASR", "base")
    if mode == "base":
        return Path(__file__).resolve().parents[2] / ".venv/cv-base"
    if mode != "turbo":
        raise ValueError("Unknown local ASR mode")
    signatures = _turbo_signatures()
    attestation = TURBO_DIR / "model-attestation.json"
    _private_turbo_file(attestation)
    if attestation.stat().st_size > 16384:
        raise ValueError("Invalid model attestation")
    data = json.loads(attestation.read_text())
    expected = json.loads(json.dumps({"schema": 1, "revision": TURBO_REVISION,
                                      "files": TURBO_FILES, "signatures": signatures}))
    if data != expected:
        raise ValueError("Local model needs explicit verification")
    # Prevent the local loader from fetching a remote model on a missing path.
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[key] = "1"
    return TURBO_DIR


def onset(pcm, rate, word_start):
    """Require voiced speech near the aligned word and reject preceding noise."""
    if rate < 8000 or not np.isfinite(word_start) or word_start < 0:
        return None
    n = rate // 100
    frames = pcm[:len(pcm) // n * n].reshape(-1, n).astype(np.float64) / 32768
    if len(frames) < 3:
        return None
    active = np.mean(frames * frames, axis=1) >= 1e-4
    sustained = np.flatnonzero(active[:-2] & active[1:-1] & active[2:])
    if not sustained.size:
        return None
    first = int(sustained[0]) * 10
    # Whisper can align a word to time zero even when a noise burst precedes
    # it. Require periodic speech near the first energy, with no earlier
    # significant transient. Ambiguous unvoiced starts remain unverified.
    energetic = np.flatnonzero(active)
    if not energetic.size or first - int(energetic[0]) * 10 > 30:
        return None
    voiced = None
    window = int(rate * .03)
    lo, hi = int(rate / 350), int(rate / 70)
    for i in range(int(sustained[0]), min(len(frames) - 2, int(sustained[0]) + 9)):
        sample = pcm[i*n:i*n+window].astype(np.float64)
        if len(sample) != window:
            break
        sample -= sample.mean()
        energy = np.dot(sample, sample)
        if energy <= 0 or np.count_nonzero(np.diff(np.signbit(sample))) < 3:
            continue
        corr = np.correlate(sample, sample, mode="full")[window-1:]
        if np.max(corr[lo:hi]) / energy >= .55:
            voiced = i * 10
            break
    if voiced is None or voiced - first > 80:
        return None
    if abs(first - word_start * 1000) > 80:
        return None
    return first


def verify(data, expected):
    origin = data.get("origin")
    if type(origin) not in (int, float) or not math.isfinite(origin):
        return None
    segments = data["segments"]
    if not segments or len(segments) > 100 or not re.fullmatch(r"[a-z]{1,24}", expected):
        return None
    raw, rate, starts = [], None, []
    playback, delivery = segments[0].get("playback"), segments[0].get("delivery")
    if not isinstance(playback, str) or not playback or not isinstance(delivery, str) or not delivery:
        return None
    for index, s in enumerate(segments):
        if (s.get("playback"), s.get("delivery"), s.get("segment")) != (playback, delivery, index):
            return None
        r = s["rate"]
        if type(r) is not int or not 8000 <= r <= 96000 or rate not in (None, r):
            return None
        rate = r
        pcm = np.frombuffer(base64.b64decode(s["pcm"], validate=True), dtype="<i2")
        start = float(s["start"])
        if not math.isfinite(start) or start < 0 or not len(pcm) or len(pcm) != s.get("samples") or len(pcm) > r * 60:
            return None
        if starts and start < starts[-1] + len(raw[-1])/r - 0.001:
            return None
        starts.append(start)
        raw.append(pcm)
    # The probe is one word; multiple scheduled buffers may have silent gaps.
    first = min(starts)
    end = max(t + len(pcm)/rate for t, pcm in zip(starts, raw))
    if end - first > 60:
        return None
    merged = np.zeros(round((end-first)*rate), dtype="<i2")
    for t, pcm in zip(starts, raw):
        i = round((t-first)*rate)
        merged[i:i+len(pcm)] = pcm
    model = selected_model()
    import mlx_whisper
    audio = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", str(rate),
         "-ac", "1", "-i", "pipe:0", "-ar", "16000", "-f", "f32le", "pipe:1"],
        input=merged.tobytes(),
    )
    # Isolated words at the file boundary are often truncated by ASR.
    # Padding changes only the ASR input, never the playback clock.
    padded = np.pad(np.frombuffer(audio, dtype="<f4"), (8000, 8000))
    result = mlx_whisper.transcribe(
        padded, path_or_hf_repo=str(model),
        word_timestamps=True, language="en", temperature=0,
        condition_on_previous_text=False, verbose=None,
    )
    if os.getenv("COURSE_PILOT_ASR", "base") == "turbo" and selected_model() != model:
        raise ValueError("Local model changed")
    words = [w for seg in result["segments"] for w in seg.get("words", [])
             if re.search(r"[a-z]", w["word"].lower())]
    if len(words) != 1 or re.sub(r"[^a-z]", "", words[0]["word"].lower()) != expected:
        return None
    offset = onset(merged, rate, max(0, float(words[0]["start"]) - .5))
    if offset is None:
        return None
    frame_start = round(offset * rate / 1000)
    frame_end = min(len(merged), frame_start + rate // 100)
    candidates = np.flatnonzero(np.abs(merged[frame_start:frame_end].astype(np.int32)) >= 33)
    if not candidates.size:
        return None
    sample_index = frame_start + int(candidates[0])
    matches = []
    for start, chunk in zip(starts, raw):
        segment_offset = round((start - first) * rate)
        if segment_offset <= sample_index < segment_offset + len(chunk):
            matches.append((start, sample_index - segment_offset))
    if len(matches) != 1:
        return None
    segment_start, local_sample = matches[0]
    content = float(data["origin"]) + 1000 * (segment_start + local_sample / rate)
    sound = data.get("sound")
    if type(sound) not in (int, float) or not math.isfinite(sound) or content < sound:
        return None
    return content


def save_disputed(data, expected, folder):
    """Keep only bounded anonymous synthetic PCM for independent review."""
    path = Path(folder)
    st = path.lstat()
    if (not path.is_absolute() or not path.is_dir() or path.is_symlink() or
            st.st_uid != os.getuid() or st.st_mode & 0o077 or
            not re.fullmatch(r"[a-z]{1,24}", expected)):
        return None
    segments = data.get("segments", [])
    if not segments or len(segments) > 100:
        return None
    rate = segments[0].get("rate")
    if type(rate) is not int or not 8000 <= rate <= 96000:
        return None
    chunks, starts = [], []
    for i, s in enumerate(segments):
        if (s.get("segment") != i or s.get("rate") != rate or
                s.get("playback") != segments[0].get("playback") or
                s.get("delivery") != segments[0].get("delivery")):
            return None
        chunk = base64.b64decode(s["pcm"], validate=True)
        start = float(s["start"])
        if not math.isfinite(start) or start < 0 or len(chunk) != 2 * s.get("samples", -1):
            return None
        if starts and start < starts[-1] + len(chunks[-1]) / (2 * rate) - .001:
            return None
        starts.append(start)
        chunks.append(chunk)
    if any(len(c) % 2 for c in chunks) or sum(map(len, chunks)) > rate * 2 * 60:
        return None
    duration = starts[-1] - starts[0] + len(chunks[-1]) / (2 * rate)
    raw_origin = data.get("origin")
    if raw_origin is not None and type(raw_origin) not in (int, float):
        return None
    origin = float(raw_origin) + starts[0] * 1000 if raw_origin is not None else None
    if (origin is not None and not math.isfinite(origin)) or not 0 < duration <= 60:
        return None
    pcm = bytearray(round(duration * rate) * 2)
    for start, chunk in zip(starts, chunks):
        index = round((start - starts[0]) * rate) * 2
        pcm[index:index+len(chunk)] = chunk
    ident = uuid.uuid4().hex
    # No account, message, playback, timestamps or original text are retained.
    fd = os.open(path / (ident + ".wav"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream, wave.open(stream, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    fd = os.open(path / (ident + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump({"expected": expected, "status": "pending", "onsetMs": None,
                   "firstSampleMs": origin}, out)
    return ident


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-turbo"]:
        try:
            attest_turbo()
        except (OSError, ValueError, KeyError, TypeError):
            print(json.dumps({"verified": False}))
            raise SystemExit(1)
        print(json.dumps({"verified": True, "revision": TURBO_REVISION}))
        raise SystemExit(0)
    try:
        data = json.load(sys.stdin)
        content = verify(data, sys.argv[1])
        review = None
        if content is None and os.getenv("COURSE_PILOT_ACOUSTIC_REVIEW"):
            review = save_disputed(data, sys.argv[1], os.environ["COURSE_PILOT_ACOUSTIC_REVIEW"])
        print(json.dumps({"content": content, "review": review}))
    except Exception:
        print(json.dumps({"content": None}))
