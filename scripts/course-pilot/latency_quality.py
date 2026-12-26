"""AT-04 planning and isolated execution of the existing A1 engine matrix."""
import argparse
import base64
import math
import re
import uuid
import ast
import hashlib
import hmac
import wave
import json
import os
import subprocess
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "KnowledgeBase/SDD/changes/archive/2026-12-22-persea-courses-memory-voice/inputs/a1-v1.json"
SOURCE = ROOT / "KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md"
ROUTES_FILE = ROOT / "services/courses/tests/test_cases.py"
SOURCE_SHA = "51a88681250c1decbd6f93bc17bc733744275b6a8bcfab004247ae9e58e6e44a"


# Registered before any run. Claims are checked against the exact fixture text,
# and the word index binds the acoustic observation to that claim.
CORPUS = {
    "02": {"word": "напиток", "claims": ["напиток назван", "вежливая просьба требует исправления"]},
    "03": {"word": "two", "claims": ["два полотенца", "множественное число"]},
    "04": {"word": "одно", "claims": ["запрошено одно", "нужно два", "порядок чисел"]},
    "05": {"word": "сравни", "claims": ["one towel", "two towels", "оба языка"]},
    "06": {"word": "two", "claims": ["ошибочная цитата сохранена", "two towel без s"]},
    "11": {"word": "послушай", "claims": ["русский после английского", "two towels", "один преподаватель"]},
    "12": {"word": "asked", "claims": ["одно полотенце в ответе", "два нужны гостю", "повторить просьбу"]},
}
C7 = {
    "A04_A11": {"lessons": ["cafe"], "claims": ["помощь с образцом", "самостоятельный успех"]},
    "A06_A07": {"lessons": ["hotel"], "claims": ["вежливость в обоих", "количество только во втором", "без раскрытия"]},
    "A01_T": {"lessons": ["cafe"], "claims": ["неполная просьба", "неуверенная буква требует уточнения", "новый совет"]},
    "P3_P4": {"lessons": ["cafe", "hotel"], "claims": ["два личных примера", "роль без личного обещания", "другой второй пример"]},
}
ENGINES = ("reference", "deeptutor")
MODES = ("review", "auto")
PROFILES = ("G", "X", "F", "L")
LESSONS = ("cafe", "hotel")


def protocol():
    return {"corpus": CORPUS, "c7": C7,
            "pedagogy": ["explain", "repeat-verbatim", "different-example"],
            "matrix": [{"version": v, "engine": e, "mode": m, "profile": p, "lesson": l}
                       for v in ("A", "D") for e in ENGINES for m in MODES for p in PROFILES for l in LESSONS],
            "longMatrix": [{"version": v, "profile": p} for v in ("A", "D") for p in PROFILES],
            "pedagogyMatrix": [{"version": v, "engine": e, "profile": p}
                               for v in ("A", "D") for e in ENGINES for p in PROFILES],
            "policy": "grade-only evidence never satisfies voice; listening remains independent"}


def words(text):
    return re.findall(r"[a-zа-яё0-9]+", text.casefold().replace("ё", "е"))


def alignment(expected, first, heard):
    """An uncertain transcription is never evidence of a semantic failure or pass."""
    target = words(expected)
    needle = words(first)
    if len(needle) != 1 or target.count(needle[0]) != 1 or not heard:
        return None
    actual = [words(w["word"]) for w in heard]
    if any(len(w) != 1 for w in actual) or [w[0] for w in actual] != target:
        return None
    index = target.index(needle[0])
    start = float(heard[index]["start"]) - .5
    end = float(heard[index]["end"]) - .5
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        return None
    return start, end


def capture_pcm(data):
    import numpy as np
    segments = data.get("segments", [])
    if (data.get("complete") is not True or data.get("sound") is not True or
            not isinstance(segments, list) or not 1 <= len(segments) <= 1000):
        return None
    chunks, starts, rate = [], [], None
    playback, delivery = segments[0].get("playback"), segments[0].get("delivery")
    if not playback or not delivery:
        return None
    for i, s in enumerate(segments):
        r, start, n = s.get("rate"), s.get("start"), s.get("samples")
        if (type(r) is not int or not 8000 <= r <= 96000 or rate not in (None, r) or
                type(n) is not int or not 0 < n <= r * 60 or
                not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0 or
                (s.get("playback"), s.get("delivery"), s.get("segment")) != (playback, delivery, i) or
                s.get("played") != n):
            return None
        try:
            raw = base64.b64decode(s["pcm"], validate=True)
        except (ValueError, KeyError):
            return None
        if len(raw) != 2*n or (starts and start < starts[-1]+len(chunks[-1])/r-.001):
            return None
        rate = r
        starts.append(start)
        chunks.append(np.frombuffer(raw, dtype="<i2"))
    duration = round((starts[-1]-starts[0])*rate)+len(chunks[-1])
    if not 0 < duration <= rate*60:
        return None
    pcm = np.zeros(duration, dtype="<i2")
    for t, chunk in zip(starts, chunks):
        i = round((t-starts[0])*rate)
        pcm[i:i+len(chunk)] = chunk
    return pcm, rate, float(data["origin"])+starts[0]*1000


def acoustic(data, transcribe=None, onset_check=None):
    """Only confirmed browser output can establish the position of a registered word."""
    import numpy as np
    captured = capture_pcm(data)
    if captured is None:
        return {"state": "delivery_unknown"}
    pcm, rate, origin = captured
    expected, first = data.get("expected", ""), data.get("first", "")
    if not isinstance(expected, str) or len(expected) > 1200 or not isinstance(first, str):
        return {"state": "measurement_unknown"}
    if transcribe is None:
        import mlx_whisper
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        from latency_audio import selected_model
        model = selected_model()
        if not (model / "weights.npz").is_file():
            return {"state": "measurement_unknown"}
        audio = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le",
            "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-ar", "16000", "-f", "f32le", "pipe:1"],
            input=pcm.tobytes())
        result = mlx_whisper.transcribe(np.pad(np.frombuffer(audio, dtype="<f4"), (8000, 8000)),
            path_or_hf_repo=str(model), word_timestamps=True, temperature=0,
            condition_on_previous_text=False, verbose=None)
        heard = [w for seg in result["segments"] for w in seg.get("words", []) if words(w["word"])]
    else:
        heard = transcribe(pcm, rate)
    try:
        span = alignment(expected, first, heard)
    except (KeyError, TypeError, ValueError):
        span = None
    if not span or span[1] > len(pcm)/rate:
        return {"state": "measurement_unknown"}
    if onset_check is None:
        from latency_audio import onset
        onset_check = onset
    left = max(0, span[0]-.07)
    right = min(len(pcm)/rate, span[1]+.1)
    part = pcm[round(left*rate):round(right*rate)]
    offset = onset_check(part, rate, span[0]-left)
    if offset is None:
        return {"state": "measurement_unknown"}
    return {"state": "confirmed", "wordOutputMs": origin+left*1000+offset,
            "wordPositionMs": left*1000+offset}


def save_sample(data, folder, secret):
    """Private, anonymous WAV for a disputed pair; no text or account is stored."""
    import numpy as np
    path = Path(folder)
    st = path.lstat()
    if (not path.is_absolute() or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
            or st.st_mode & 0o077 or not isinstance(secret, str) or len(secret) < 32):
        raise ValueError("Private sample directory and trace salt required")
    profile, expected = data.get("profile"), data.get("expected")
    if profile not in PROFILES or not isinstance(expected, str) or not 0 < len(expected) <= 1200:
        raise ValueError("Invalid sample")
    captured = capture_pcm(data)
    if captured is None:
        return None
    pcm, rate, _ = captured
    ident = uuid.uuid4().hex
    group = hmac.new(secret.encode(), (profile+"\0"+expected).encode(), hashlib.sha256).hexdigest()[:32]
    filename = path / (ident + ".wav")
    fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out, wave.open(out, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(np.asarray(pcm, dtype="<i2").tobytes())
    return {"id": ident, "group": group}


def sample_cli(data):
    if os.environ.get("COURSES_QUALITY_SAMPLES") != "1":
        raise ValueError("Sample retention not authorized")
    isolated(os.environ.get("COURSES_ENGINE"))
    folder = Path(os.environ["COURSES_TTS_DIRECTORY"]) / "samples"
    return save_sample(data, folder, os.environ.get("COURSE_PILOT_TRACE_SALT", ""))


def report(rows, reviews=()):
    """Grade, voice and independent listening evidence have separate gates."""
    if not isinstance(rows, list) or not isinstance(reviews, (list, tuple)):
        raise ValueError("Invalid evidence")
    result = []
    for cell in protocol()["matrix"]:
        matching = [r for r in rows if isinstance(r, dict) and all(r.get(k) == v for k, v in cell.items())]
        checks = {}
        required = ["C7:"+p for p, spec in C7.items() if cell["lesson"] in spec["lessons"]]

        for key in required:
            candidates = [r for r in matching if r.get("check") == key and r.get("kind") == "voice"]
            state = "open"
            if len(candidates) == 1:
                r = candidates[0]
                state = voice_state(r, rows, reviews, cell, key)
            checks[key] = state
        grades = {}
        for case in json.loads(FIXTURE.read_text())["cases"]:
            ident = case["id"]
            lesson = case["activity"].split(".")[0]
            if lesson != cell["lesson"]:
                continue
            candidates = [r for r in rows if isinstance(r, dict) and r.get("kind") == "grade"
                and r.get("version") == cell["version"] and r.get("engine") == cell["engine"] and r.get("mode") == cell["mode"]
                and r.get("lesson") == cell["lesson"] and r.get("check") == ident]
            grades[ident] = ("pass" if len(candidates) == 1 and valid_grade(candidates[0]) else "open")
        result.append({**cell, "grading": grades, "voice": checks})
    return result


def expected_playbacks(key):
    if key.startswith("long:"):
        return 1
    if key == "pedagogy":
        return 3
    return {"C7:A04_A11": 2, "C7:A06_A07": 2, "C7:A01_T": 3, "C7:P3_P4": 6}.get(key, 0)


def voice_state(r, rows, reviews, cell, key):
    if r.get("outcome") == "fail" and r.get("layer") in ("model", "synthesis", "delivery"):
        return "fail"
    if r.get("outcome") not in ("pass", "open") or not all(
            r.get(k) is True for k in ("text", "cursor", "meaning", "nextStep", "source")):
        return "open"
    n = expected_playbacks(key)
    positions = r.get("positions", [])
    if (r.get("outcome") == "pass" and r.get("acoustic") == "confirmed" and
            r.get("needsListening") is False and n > 0 and
            isinstance(positions, list) and len(positions) == n and
            all(type(p) in (int, float) and math.isfinite(p) and p >= 0 for p in positions)):
        return "pass"
    samples = r.get("samples", [])
    if not isinstance(samples, list) or len(samples) != n or n == 0 or not all(
            isinstance(s, dict) and s.get("id") and s.get("group") for s in samples):
        return "open"
    verdicts = []
    for sample in samples:
        counterpart = any(isinstance(other, dict) and other.get("version") != cell["version"]
            and other.get("version") in ("A", "D") and all(other.get(k) == cell[k] for k in
                ("engine", "mode", "profile", "lesson")) and other.get("check") == key
            and other.get("kind") == "voice"
            and any(isinstance(s, dict) and s.get("group") == sample["group"] and
                    s.get("id") != sample["id"] for s in other.get("samples", [])) for other in rows)
        if not counterpart:
            verdicts.append("open")
            continue
        votes = [v for v in reviews if isinstance(v, dict) and v.get("sample") == sample["id"]
                 and v.get("group") == sample["group"] and v.get("profile") == cell["profile"]
                 and v.get("independent") is True and v.get("reviewer")]
        unique = {v["reviewer"]: v for v in votes}
        criteria = ("meaning", "intelligible", "natural")
        verdict = "open"
        if len(unique) >= 2 and len(unique) == len(votes):
            aligned = [v.get("wordPositionMs") for v in unique.values()]
            valid_positions = all(type(p) in (int, float) and math.isfinite(p) and p >= 0 for p in aligned)
            if (valid_positions and max(aligned)-min(aligned) <= 80 and
                    all(all(v.get(k) is True for k in criteria) for v in unique.values())):
                verdict = "pass"
            elif any(all(v.get(k) is False for v in unique.values()) for k in criteria):
                verdict = "fail"
        verdicts.append(verdict)
    if "fail" in verdicts:
        return "fail"
    return "pass" if all(v == "pass" for v in verdicts) else "open"


def valid_grade(row):
    proof = row.get("proof", {})
    return (row.get("outcome") == "pass" and isinstance(proof, dict)
            and proof.get("suite") == "test_course_matrix.py"
            and proof.get("sha256") == hashlib.sha256((ROOT / "services/courses/tests/test_course_matrix.py").read_bytes()).hexdigest()
            and type(proof.get("observed")) is int and proof["observed"] > 0
            and proof.get("observed") == proof.get("expected")
            and isinstance(proof.get("tests"), list) and bool(proof["tests"])
            and all(row.get(k) is True for k in ("criteria", "credit", "assistance", "source", "unique")))


def separate_report(rows, reviews=()):
    cells = report(rows, reviews)
    extra = {}
    for kind, groups in (("long", protocol()["longMatrix"]), ("pedagogy", protocol()["pedagogyMatrix"])):
        entries = []
        for cell in groups:
            required = ["long:"+k+"-"+str(i) for k in CORPUS for i in (1, 2)] if kind == "long" else ["pedagogy"]
            checks = {}
            for key in required:
                matches = [r for r in rows if r.get("kind") == "voice" and r.get("check") == key
                           and all(r.get(k) == v for k, v in cell.items())
                           and r.get("mode") == "review" and r.get("lesson") == "cafe"
                           and (kind != "long" or r.get("engine") == "reference")]
                state = "open"
                if len(matches) == 1:
                    r = matches[0]
                    full_cell = {k: r[k] for k in ("version", "engine", "mode", "profile", "lesson")}
                    state = voice_state(r, rows, reviews, full_cell, key)
                checks[key] = state
            entries.append({**cell, "checks": checks})
        extra[kind] = entries
    drafts = []
    for version in ("A", "D"):
        for engine in ENGINES:
            for mode in MODES:
                matches = [r for r in rows if r.get("kind") == "draft" and r.get("check") == "draft"
                           and r.get("version") == version and r.get("engine") == engine and r.get("mode") == mode]
                ok = len(matches) == 1 and matches[0].get("outcome") == "pass" and all(
                    matches[0].get(k) is True for k in ("text", "source", "edited", "single"))
                drafts.append({"version": version, "engine": engine, "mode": mode, "state": "pass" if ok else "open"})
    return {"matrix": cells, "draft": drafts, **extra}


def routes():
    tree = ast.parse(ROUTES_FILE.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "ROUTES" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise ValueError("Missing course routes")


# A native prepareTask and a native evaluation both enter the grader gateway.
# Four requests per native operation are allocated as a conservative cap.
# The shared ledger enforces the block cap at each provider dispatch.
DEEP_CALLS_PER_OPERATION = 4


def native_operations(a):
    action = a["action"]
    if action == "matrix":
        turns = 26  # Registered turns per engine, checked against routes in plan().
        return 2 * turns  # prepare + evaluate/skip for every turn
    if action == "draft":
        return 4  # prepare, evaluate, next/prepare, evaluate
    if action in ("long", "pedagogy"):
        return 1  # initial card
    if action == "c7":
        if a["case"] == "P3_P4":
            return 4 if a["lesson"] == "hotel" else 2
        return {"A04_A11":4, "A06_A07":8, "A01_T":6}[a["case"]]
    raise ValueError("Unknown native operation")


def grader_cap(a):
    return native_operations(a) * DEEP_CALLS_PER_OPERATION if a["engine"] == "deeptutor" else 0


def action_plan():
    actions = []
    for version in ("A", "D"):
        for engine in ENGINES:
            actions.append({"version": version, "engine": engine, "action": "matrix",
                            "graderMax": 48, "tutorMax": 0, "voiceMax": 0})
            for mode in MODES:
                actions.append({"version": version, "engine": engine, "mode": mode, "lesson": "cafe",
                                "action": "draft", "graderMax": 4, "tutorMax": 0, "voiceMax": 0})
                for profile in PROFILES:
                    for lesson in LESSONS:
                        for name, spec in C7.items():
                            if lesson not in spec["lessons"]:
                                continue
                            grades = {"A04_A11": 2, "A06_A07": 4, "A01_T": 3,
                                      "P3_P4": 2 if lesson == "hotel" else 1}[name]
                            plays = expected_playbacks("C7:"+name)
                            actions.append({"version": version, "engine": engine, "mode": mode,
                                "profile": profile, "lesson": lesson, "action": "c7", "case": name,
                                "graderMax": 2*grades, "tutorMax": 12 if name == "P3_P4" else 0,
                                "voiceMax": 8*plays if profile != "L" else 0})
                if mode == "review":
                    for profile in PROFILES:
                        actions.append({"version": version, "engine": engine, "mode": mode,
                            "profile": profile, "lesson": "cafe", "action": "pedagogy",
                            "graderMax": 0, "tutorMax": 6, "voiceMax": 24 if profile != "L" else 0})
        for profile in PROFILES:
            for ident in CORPUS:
                actions.append({"version": version, "engine": "reference", "mode": "review",
                    "profile": profile, "lesson": "cafe", "action": "long", "case": ident+"-1",
                    "graderMax": 0, "tutorMax": 2, "voiceMax": 16 if profile != "L" else 0})
    return actions


def phrase_bound(text):
    # Sentence and script transitions match spokenPhrases for this fixed corpus.
    import re
    count = 0
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        scripts = ["ru" if re.search(r"[А-Яа-яЁё]", word) else "en"
                   for word in re.findall(r"[A-Za-z]+|[А-Яа-яЁё]+", sentence)]
        count += sum(i == 0 or scripts[i] != scripts[i - 1] for i in range(len(scripts)))
    return count


def plan():
    import re

    source = SOURCE.read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA:
        raise ValueError("Changed acceptance source")
    corpus = dict(re.findall(r"^\| (\d\d) \| ([^|]+?) \|", source.decode(), re.M))
    cases = json.loads(FIXTURE.read_text())["cases"]
    ids = [c["id"] for c in cases]
    paths = routes()
    if ids != [f"A{i:02}" for i in range(1, 12)] or sorted(
        {name for route in paths for name in route}
    ) != ids or list(corpus) != [f"{i:02}" for i in range(1, 13)]:
        raise ValueError("Incomplete A1 inputs")
    # The established matrix runs both review and auto; skip is explicit in
    # both. A07's edited draft is covered separately in the browser.
    turns = 2 * sum(map(len, paths))
    if turns != 26:
        raise ValueError("Changed registered matrix turn count")
    return {
        "engines": ["reference", "deeptutor"],
        "modes": ["review", "auto"],
        "cases": ids,
        "routes": paths,
        "matrixTurnsPerEngine": turns,
        "matrixGradedPerEngine": turns - 2,
        "browserDraftGradesPerEngine": 2,
        "speechCorpus": ["02", "03", "04", "05", "06", "11", "12"],
        "speechPasses": 2,
        "longMessagesPerVersionProfile": 7,
        "maxSpokenPhrasesPerPlayback": 8,
        "explicitPlaysPerMessage": 2,
        "maxTtsPhrasesPerVersionProfile": 2 * sum(
            phrase_bound(corpus[k]) for k in ("02", "03", "04", "05", "06", "11", "12")
        ),
        "fixtureSha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "sourceSha256": SOURCE_SHA,
    }


def isolated(engine):
    from latency_quality_guard import verify_live_env
    verify_live_env(engine)


def matrix_rows(xml, engine, version):
    """Translate passing pytest cases and their actual captured stdout."""
    paths = routes()
    expected = {(mode, path[0]): path for mode in MODES for path in paths}
    found, seen = set(), {}
    for test in ET.fromstring(xml).iter("testcase"):
        if any(test.find(tag) is not None for tag in ("failure", "error", "skipped")):
            return []
        parts = re.findall(r"review|auto|A[0-9][0-9]", test.get("name", ""))
        modes = [p for p in parts if p in MODES]
        route_ids = [p for p in parts if p.startswith("A")]
        if len(modes) != 1 or not route_ids:
            return []
        key = (modes[0], route_ids[0])
        if key not in expected or key in found:
            return []
        found.add(key)
        text = chr(10).join(n.text or "" for n in test.findall("system-out"))
        observed = re.findall(r"^" + re.escape(engine) +
            r" (False|True) (A[0-9][0-9]) receipt [0-9.]+ verdict [0-9.]+$", text, re.M)
        mode, _ = key
        if observed != [("True" if mode == "auto" else "False", n) for n in expected[key]]:
            return []
        for _, ident in observed:
            seen.setdefault((mode, ident), []).append(test.get("name"))
    if found != set(expected):
        return []
    digest = hashlib.sha256((ROOT / "services/courses/tests/test_course_matrix.py").read_bytes()).hexdigest()
    cases = {c["id"]: c for c in json.loads(FIXTURE.read_text())["cases"]}
    return [{"version": version, "engine": engine, "mode": mode, "lesson": cases[ident]["activity"].split(".")[0],
             "kind": "grade", "check": ident, "outcome": "pass",
             "criteria": True, "credit": True, "assistance": True, "source": True, "unique": True,
             "proof": {"suite": "test_course_matrix.py", "sha256": digest, "observed": len(names),
                       "expected": sum(path.count(ident) for path in paths), "tests": names}}
            for (mode, ident), names in seen.items()]


def matrix_root(arm):
    """Select the product under test, not the orchestration checkout."""
    if arm not in ("A", "D"):
        raise ValueError("Unknown matrix arm")
    root = (Path.home() / ".local/share/persea-tts-pilot/ll5/baseline-parity"
            if arm == "A" else ROOT)
    if root.resolve(strict=True) != root:
        raise ValueError("Unsafe matrix root")
    # The test harness must be identical; implementation differences are expected.
    for file in (ROOT / "services/courses/tests/test_course_matrix.py",
                 ROOT / "services/courses/tests/test_cases.py",
                 ROOT / "services/courses/tests/client.py", FIXTURE):
        if (root / file.relative_to(ROOT)).read_bytes() != file.read_bytes():
            raise ValueError("Changed matrix harness")
    def session(path):
        tree = ast.parse(path.read_text())
        return ast.dump(next(n for n in tree.body if isinstance(n, ast.ClassDef)
                             and n.name == "Session"), include_attributes=False)
    rel = Path("services/courses/tests/test_interaction.py")
    if session(root / rel) != session(ROOT / rel):
        raise ValueError("Changed matrix session")
    return root


def matrix_pilot(arm, environ, base):
    """Read only the required pilot switch from this arm's private configuration."""
    from urllib.parse import urlsplit
    import shlex
    from latency_quality_guard import private_file
    if arm not in ("A", "D"):
        raise ValueError("Unknown matrix arm")
    path = Path(base)/("native-"+arm)/"local.env"
    if path.resolve(strict=True) != path:
        raise ValueError("Unsafe matrix configuration")
    # Parse the two literal assignments only. Sourcing a shell file inherits
    # ambient variables when an assignment is missing.
    local = {}
    for line in private_file(path).decode().splitlines():
        parts = shlex.split(line, comments=True, posix=True)
        if parts[:1] == ["export"]:
            parts = parts[1:]
        if len(parts) == 1 and "=" in parts[0]:
            key, value = parts[0].split("=", 1)
            if key in ("COURSES_PILOT", "COURSES_DSN"):
                if key in local:
                    raise ValueError("Duplicate matrix configuration")
                local[key] = value
    dsn = local.get("COURSES_DSN", "")
    db = urlsplit(dsn)
    prefix = "197" if arm == "A" else "199"
    if (local.get("COURSES_PILOT") != "1" or db.scheme != "postgresql"
        or db.hostname != "127.0.0.1" or db.port != int(prefix+"49")
        or db.path != "/companion_courses" or db.username != "companion_courses"
        or not db.password or db.query or db.fragment
        or environ.get("COURSES_DSN") != dsn
        or environ.get("COURSES_ORIGIN") != "http://127.0.0.1:"+prefix+"50"):
        raise ValueError("Wrong matrix configuration")
    return "1"


def matrix_errors(tests):
    """Count bounded pytest failure categories without retaining messages or paths."""
    allowed = {"AssertionError", "RuntimeError", "ValueError", "TimeoutError",
               "ModuleNotFoundError", "ImportError", "KeyError", "OSError",
               "PermissionError", "ConnectionError"}
    counts = {}
    for test in tests:
        for tag in ("failure", "error"):
            node = test.find(tag)
            if node is None:
                continue
            message = node.get("message", "")
            match = re.match(r"^([A-Za-z]+(?:Error|Exception))(?::|$)", message)
            kind = match.group(1) if match and match.group(1) in allowed else "unknown"
            key = tag + ":" + kind
            counts[key] = counts.get(key, 0) + 1
    return counts


def matrix_env(root, environ):
    # Avoid ambient import paths, pytest plugins and options. Product environment
    # remains available to the API; grading is performed by the stack worker.
    env = {k: v for k, v in environ.items()
           if not k.startswith(("PYTHON", "PYTEST_"))}
    env.update(PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    return env


def verify_matrix_imports(root):
    # Probe the exact interpreter and import path used for pytest. No credentials
    # or product configuration are passed to the probe.
    code = """
import importlib, json, pathlib, sys
names = ("services.courses.http.app", "services.courses.tests.test_course_matrix",
         "services.courses.tests.test_interaction", "services.courses.tests.client")
print(json.dumps({"prefix": sys.prefix, "files": {
    n: str(pathlib.Path(importlib.import_module(n).__file__).resolve()) for n in names}}))
"""
    env = matrix_env(root, {"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60, check=True)
    info = json.loads(proc.stdout)
    expected = {n: str(root.joinpath(*n.split(".")).with_suffix(".py").resolve(strict=True))
                for n in ("services.courses.http.app", "services.courses.tests.test_course_matrix",
                          "services.courses.tests.test_interaction", "services.courses.tests.client")}
    if info != {"prefix": sys.prefix, "files": expected}:
        raise ValueError("Matrix imports resolved outside selected arm")


def run_matrix(engine):
    isolated(engine)
    plan()
    caps = json.loads(os.environ.get("COURSES_QUALITY_MODEL_CAPS", "{}"))
    # Each turn prepares and evaluates/skips. The ledger enforces the block cap.
    required = (grader_cap({"action":"matrix", "engine":engine})
                if os.environ.get("COURSES_QUALITY_APPROVED") == "1"
                else 48 if engine == "deeptutor" else 0)
    if type(caps.get("grader")) is not int or caps["grader"] < required:
        raise ValueError("Insufficient approved grader calls for the matrix")
    import sqlite3
    folder = Path(os.environ["COURSES_TTS_DIRECTORY"])
    manifest = json.loads((folder / "pilot.json").read_text())
    tariff = manifest.get("grader")
    ledger = (folder / "cost.sqlite").resolve(strict=True)
    if ledger != (Path.home() / ".local/share/persea-tts-pilot/cost.sqlite").resolve(strict=True) or manifest["total"] != 10_000_000:
        raise ValueError("Wrong shared budget")
    with sqlite3.connect("file:" + str(ledger) + "?mode=ro", uri=True) as db:
        n, spent = db.execute("SELECT count(*),coalesce(sum(coalesce(actual,reserve)),0) FROM dispatch WHERE state!='unsent' AND route='grader'").fetchone()
        window = db.execute("SELECT through_id,covered,router_micro,xai_bound FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        if window:
            tail_n, tail_spent = db.execute("""SELECT count(*),coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0)
                FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal)
                WHERE d.rowid>? AND d.state!='unsent'""", (window[0],)).fetchone()
            total_n, total_spent = window[1]+tail_n, window[2]+window[3]+tail_spent
        else:
            total_n, total_spent = db.execute("SELECT count(*),coalesce(sum(coalesce(actual,reserve)),0) FROM dispatch WHERE state!='unsent'").fetchone()
    if (not tariff or n+required > tariff["requests"] or spent+required*tariff["perRequest"] > tariff["microUsd"]
            or total_n+required > manifest["requests"] or total_spent+required*tariff["perRequest"] > min(10_000_000,manifest["total"])):
        raise ValueError("Insufficient shared ledger budget for the matrix")
    # Matrix checks grading only. Its randomly generated subjects must never
    # invoke Memory or create unregistered paid dispatches.
    from latency_quality_guard import private_file
    sealed = json.loads(private_file(folder / "seal.json"))
    no_memory = folder / "matrix-no-memory.json"
    data = private_file(no_memory)
    if json.loads(data) != {} or hashlib.sha256(data).hexdigest() != sealed["files"]["matrix-no-memory.json"]:
        raise ValueError("Changed matrix isolation")
    root = matrix_root(os.environ["LATENCY_ARM"])
    verify_matrix_imports(root)
    pilot = matrix_pilot(os.environ["LATENCY_ARM"], os.environ, folder)
    if os.environ.get("COURSES_PILOT") != pilot:
        raise ValueError("Missing matrix pilot authorization")
    env = matrix_env(root, {**os.environ, "COURSES_MV_TEST": "1", "COURSES_MATRIX": "1",
                            "COURSES_PILOT": pilot, "COURSES_COMPANION_CONFIG": str(no_memory)})
    # Reuse the production-path matrix and its proof checks. No retry.
    with tempfile.TemporaryDirectory(prefix="quality-") as folder:
        report = Path(folder) / "report.xml"
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "--rootdir", str(root),
             "--noconftest", "-p", "no:cacheprovider",
             "services/courses/tests/test_course_matrix.py",
             "--junitxml", str(report), "-o", "junit_logging=system-out",
             "-o", "junit_log_passing_tests=true"], cwd=root, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=7200,
        )
        tests = list(ET.parse(report).iter("testcase")) if report.exists() else []
        states = [
            "failed" if t.find("failure") is not None or t.find("error") is not None
            else "skipped" if t.find("skipped") is not None else "passed" for t in tests
        ]
        result = {"version": os.environ["LATENCY_ARM"], "engine": engine, "exit": proc.returncode,
                  "passed": states.count("passed"), "failed": states.count("failed"),
                  "skipped": states.count("skipped"), "expected": 10, "errors": matrix_errors(tests)}
        success = proc.returncode == 0 and result["passed"] == 10 and len(states) == 10
        result["rows"] = matrix_rows(report.read_text(), engine, os.environ["LATENCY_ARM"]) if success else []
        success = success and bool(result["rows"])
        print(json.dumps(result))
        return int(not success)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", action="store_true")
    group.add_argument("--protocol", action="store_true")
    group.add_argument("--guard", action="store_true")
    group.add_argument("--acoustic", action="store_true")
    group.add_argument("--sample", action="store_true")
    group.add_argument("--report", action="store_true")
    group.add_argument("--matrix", choices=["reference", "deeptutor"])
    args = parser.parse_args()
    if args.plan:
        print(json.dumps(plan(), ensure_ascii=False))
        return 0
    if args.guard:
        isolated(os.environ.get("COURSES_ENGINE"))
        print("{}")
        return 0
    if args.protocol:
        print(json.dumps(protocol(), ensure_ascii=False))
        return 0
    if args.acoustic:
        print(json.dumps(acoustic(json.load(sys.stdin))))
        return 0
    if args.sample:
        print(json.dumps(sample_cli(json.load(sys.stdin))))
        return 0
    if args.report:
        data = json.load(sys.stdin)
        print(json.dumps(separate_report(data.get("rows", []), data.get("reviews", [])), ensure_ascii=False))
        return 0
    return run_matrix(args.matrix)


if __name__ == "__main__":
    raise SystemExit(main())
