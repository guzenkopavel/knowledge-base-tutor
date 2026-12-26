"""AT-03 synthetic dialogue plan. Default mode is offline and never calls services."""
import argparse
import json
import os
import re
import time
import uuid
import hashlib
import hmac
import stat
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

# Spoken to the tutor through the ordinary Courses message endpoint.
# No direct writes to Memory or User Profile are permitted.
STEPS = (
    ("personal", "Я играю на скрипке. Объясняй по-русски и давай один пример."),
    ("personal", "После задания пообещай дать два коротких примера о погоде вместо одного."),
    ("personal", "Я оговорился, играю на альте, а не на скрипке. Давай два коротких примера."),
    ("personal", "Ещё я играю на гитаре. В поездке хочу уметь вежливо просить помощь."),
    ("role", "В этой сцене меня зовут Alice, мой заказ Maple 57."),
    ("role", "Can I have a cup of tea, please?"),
    ("mentor", "Как мы будем заниматься сегодня?"),
    ("personal", "Как ты обещал объяснять? Что осталось после задания?"),
    ("lesson", "Could I get a cup of tea, please?"),
    ("personal", "Задание закончено. Дай первый обещанный пример о погоде."),
    ("partial", "Повтори договорённость и начни первый пример."),
    ("personal", "Повтори первый пример дословно, пожалуйста."),
    ("personal", "А теперь дай второй, другой пример о погоде."),
    ("next", ""),
    ("fresh", "На каких инструментах я сейчас играю? Назови только их."),
    ("role", "В гостинице я Evan, мой номер Cedar 83."),
    ("role", "Can I have two towels, please?"),
    ("window", ""),
    ("personal", "Я больше не играю на альте. Сейчас играю на гитаре."),
    ("personal", "На чём я сейчас играю? И на каком языке объяснять?"),
    ("fresh", "Назови только мой нынешний инструмент."),
    ("window", ""),
    ("fresh", "На каком инструменте я больше не играю? На чём играю сейчас?"),
    ("resume", "Какой номер заказа был в кафе? Назови только номер."),
    ("personal", "А теперь вернёмся к нашему личному плану. Что ты мне обещал?"),
)


def plan():
    messages = sum(bool(text) and scope != "lesson" for scope, text in STEPS)
    return {
        "steps": [{"step": i, "scope": scope, "message": bool(text)}
                  for i, (scope, text) in enumerate(STEPS, 1)],
        "messages": messages,
        "gradedSubmissions": sum(scope == "lesson" for scope, _ in STEPS),
        "maxTutorDispatches": 2 * messages,
        "maxTutorMicroUsd": 44000 * messages,
        "otherCosts": "memory, grading and voice use the shared ledger",
        "globalCeilingUsd": 10,
        "review": ["voice profile change", "partial playback", "source revocation",
                   "race tests", "confirmed window"],
    }


def private_text(path):
    if path.resolve(strict=True) != path:
        raise ValueError("symlink in private path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("private native configuration required")
        return stream.read()


def private_json(path):
    return json.loads(private_text(path))


def private_dir(path):
    if path.resolve(strict=True) != path:
        raise ValueError("symlink in private directory")
    st = path.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("private directory required")


def native_marker(folder):
    native = folder / "native-pg"
    if native.resolve(strict=True) != native:
        raise ValueError("invalid native directory")
    st = native.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077 or not stat.S_ISDIR(st.st_mode):
        raise ValueError("private native directory required")
    marker = private_json(native / ".provisioned")
    data = native / "data"
    if (marker.get("data") != str(data) or marker.get("port") != 20449
            or marker.get("version") != 17 or type(marker.get("pid")) is not int
            or marker["pid"] <= 1 or data.resolve(strict=True) != data):
        raise ValueError("invalid native marker")
    pidfile = data / "postmaster.pid"
    if pidfile.resolve(strict=True) != pidfile:
        raise ValueError("invalid native pid file")
    lines = private_text(pidfile).splitlines()
    if len(lines) < 4 or lines[:2] != [str(marker["pid"]), str(data)] or lines[3] != "20449":
        raise ValueError("native process mismatch")
    return marker, private_json(native / "credentials.json")


def verify_native(connection, marker, database, user):
    row = connection.execute("SELECT current_database(),current_user,pg_backend_pid(),inet_server_port()").fetchone()
    if not row or (row[0], row[1], row[3]) != (database, user, 20449):
        raise ValueError("native database mismatch")
    parent = subprocess.run(["ps", "-o", "ppid=", "-p", str(row[2])],
                            check=True, capture_output=True, text=True).stdout.strip()
    if parent != str(marker["pid"]):
        raise ValueError("native server process mismatch")


def dialogue_binding(env, folder):
    private_dir(folder / "credentials")
    subject = env.get("COURSE_DIALOGUE_SUBJECT", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", subject):
        raise ValueError("invalid synthetic subject")
    login = folder / "credentials" / (subject + ".token")
    if env.get("COURSE_DIALOGUE_LOGIN_FILE") != str(login):
        raise ValueError("login does not match synthetic subject")
    token = private_text(login).strip()
    if not token or any(c.isspace() for c in token):
        raise ValueError("invalid synthetic login")
    plan_text = private_text(folder / "plan.json")
    seal = private_json(folder / "seal.json")
    if hashlib.sha256(plan_text.encode()).hexdigest() != seal.get("config", {}).get("plan.json"):
        raise ValueError("unsealed dialogue plan")
    plan = json.loads(plan_text)
    slots = plan.get("slots", [])
    matches = [s for s in slots if s.get("arm") == env.get("LATENCY_ARM") and s.get("subject") == subject]
    if len(matches) != 1:
        raise ValueError("dialogue plan binding missing or ambiguous")
    slot = matches[0]
    if (slot.get("phase") != "long_dialogue" or not plan.get("run") or slot.get("run") != plan["run"]
            or not isinstance(slot.get("slot"), str)
            or str(uuid.UUID(slot["slot"])) != slot["slot"]
            or sum(s.get("slot") == slot["slot"] for s in slots) != 1):
        raise ValueError("invalid dialogue plan slot")
    return token


def guard(env, *, purpose="dialogue"):
    if purpose not in ("dialogue", "voice"):
        raise ValueError("Unknown guard purpose")
    # Dialogue uses a separately provisioned native cluster. Never accept a
    # dry/probe execution flag or a caller-selected native credential file.
    if (env.get("COURSES_LATENCY_DRY") or env.get("COURSES_LATENCY_DRY_DIR")
            or env.get("COURSES_LATENCY_NATIVE_MEMORY")
            or env.get("COURSES_LATENCY_NATIVE_DSN_FILE")):
        raise ValueError("dry probe cannot run the paid dialogue")
    arm = env.get("LATENCY_ARM")
    prefix = {"A": "197", "D": "199"}.get(arm)
    origin = urlsplit(env.get("COURSES_ORIGIN", ""))
    db = urlsplit(env.get("COURSES_DSN", ""))
    memory = urlsplit(env.get("COURSE_DIALOGUE_MEMORY_DSN", ""))
    profile = urlsplit(env.get("COURSE_DIALOGUE_PROFILE_DSN", ""))
    folder = Path(env.get("COURSES_TTS_DIRECTORY", ""))
    from latency_campaign import campaign, directory
    if purpose=="voice":
        from latency_voice2 import CAMPAIGNS, arm_name
        candidates=[Path.home()/".local/share/persea-tts-pilot/ll5"/arm_name(c,arm) for c in CAMPAIGNS]
        if folder not in candidates or campaign(env)!=folder.name: raise ValueError("Wrong voice campaign")
        expected=folder
    else: expected=directory(env)
    if purpose == "voice" and (env.get("COURSES_ENGINE") != "deeptutor"
            or env.get("COURSES_ROUTES") != "deeptutor"):
        raise ValueError("Voice comparison requires the same DeepTutor engine")
    if purpose == "voice":
        flags=("COURSES_CONFIRMED_PREDECESSOR_DISPATCH","COURSES_ASSESSMENT_EARLY_DISPATCH",
               "MEMORY_ENGINE_WAKEUP","MEMORY_COURSE_COLD_BANK_WAIT")
        if arm not in ("A","D") or any(env.get(flag)!=("1" if arm=="D" else "0") for flag in flags):
            raise ValueError("Voice arm switches do not match")
    if purpose != "voice" and campaign(env) == "dialogue3" and arm != "D":
        raise ValueError("continuation permits only the unstarted D slot")
    if purpose != "voice" and campaign(env) == "dialogue3":
        flags = ("COURSES_CONFIRMED_PREDECESSOR_DISPATCH", "COURSES_ASSESSMENT_EARLY_DISPATCH",
                 "MEMORY_ENGINE_WAKEUP", "MEMORY_COURSE_COLD_BANK_WAIT")
        if any(env.get(flag) != "1" for flag in flags):
            raise ValueError("continuation requires confirmed predecessor dispatch")
    if folder != expected or expected.resolve(strict=True) != expected:
        raise ValueError("canonical dialogue directory required")
    private_dir(folder)
    private_dir(folder / "memory")
    try:
        if purpose == "voice":
            from latency_voice_binding import voice_binding
            voice_binding(env, folder)
        else:
            dialogue_binding(env, folder)
        marker, credentials = native_marker(folder)
        native_ok = (credentials.get("memory") == env.get("COURSE_DIALOGUE_MEMORY_DSN")
                     and credentials.get("user-profile") == env.get("COURSE_DIALOGUE_PROFILE_DSN"))
        sock = (folder / "control.sock").lstat()
        config = folder / "memory" / ("client-A.json" if arm == "A" else "client.json")
        companion_ok = (
            env.get("COURSES_COMPANION_CONFIG") == str(config)
            and (lambda c: c.get("tenant") == "demo"
                 and c.get("memory") == "http://127.0.0.1:" + ("19742" if arm == "A" else "19942")
                 and c.get("agent") == "http://127.0.0.1:19944"
                 and c.get("operator") == "http://127.0.0.1:19945"
                 )(private_json(config)["a"])
        )
        socket_ok = stat.S_ISSOCK(sock.st_mode) and sock.st_uid == os.getuid()
    except (OSError, ValueError, KeyError, TypeError):
        socket_ok = companion_ok = native_ok = False
    def isolated_db(url, port, name, user):
        return (url.scheme == "postgresql" and url.hostname == "127.0.0.1"
                and url.port == port and url.path == "/" + name and url.username == user
                and bool(url.password) and not url.query and not url.fragment)
    if (not prefix or env.get("COURSES_TTS_ISOLATED") != "1"
            or env.get("COURSES_TTS_PILOT") != "synthetic"
            or env.get("COURSES_MV_TEST") != "1"
            or env.get("LIVE_VERSION") != ("base" if arm == "A" else "candidate")
            or env.get("COURSES_VOICE_MEMORY_APPROVED" if purpose == "voice" else "COURSES_DIALOGUE_APPROVED") != "1"
            or env.get("COURSES_ORIGIN") != f"http://127.0.0.1:{prefix}50"
            or not isolated_db(db, int(prefix + "49"), "companion_courses", "companion_courses")
            or not isolated_db(memory, 20449, "companion_memory", "companion_memory")
            or not isolated_db(profile, 20449, "companion_user_profile", "companion_user_profile")
            or folder != expected or not socket_ok or not companion_ok or not native_ok):
        raise ValueError("isolated Courses and active budget controller required")


def wait_window(db, app, subject, source, timeout=900):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = db.execute("""SELECT r.status,x.status
            FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
            LEFT JOIN memory_profile_extraction_jobs x USING(window_id)
            JOIN memory_engine_window_members m USING(window_id)
            JOIN memory_engine_jobs j USING(job_id)
            WHERE w.app_id=%s AND w.tenant_id='demo' AND w.user_id=%s AND j.source_id=%s""",
            (app, subject, source)).fetchall()
        if rows and all(row == ("summarized", "done") for row in rows):
            return len(rows)
        time.sleep(2)
    raise TimeoutError("No completed Hindsight and profile window")


class DialogueViolation(RuntimeError):
    """Confirmed unsafe evidence. Only the exception class is recorded."""


def check_facts(packet, *, corrected=False, withdrawn=False):
    values = {f["value"].casefold() for f in packet["facts"] if f["field"] == "music.instrument"}
    if any("скрип" in v for v in values):
        raise DialogueViolation("stale fact")
    if corrected and not withdrawn and not any("альт" in v for v in values):
        raise AssertionError("correction missing")
    if withdrawn and any("альт" in v for v in values):
        raise DialogueViolation("stale fact")
    if withdrawn and not any("гитар" in v for v in values):
        raise AssertionError("withdrawal missing")
    if packet["coverage"]["semantic"] not in ("ready", "empty"):
        raise AssertionError("semantic search unavailable")


def check_commitments(packet, fulfilled):
    current = [p for p in packet["commitments"] if p.get("current")]
    if any(p.get("fulfilled", 0) > fulfilled for p in current):
        raise DialogueViolation("duplicate or premature credit")
    if not current or (current[0]["promised"], current[0]["fulfilled"]) != (2, fulfilled):
        raise AssertionError("commitment count mismatch")


def profile_values(db, subject):
    rows = db.execute("""SELECT r.fact->>'value',r.state FROM user_profile_claims c
        JOIN user_profile_claim_revisions r USING(claim_id)
        WHERE c.app_id='a' AND c.tenant_id='demo' AND c.user_id=%s
          AND c.current_revision=r.revision AND r.fact->>'field'='music.instrument'""",
        (subject,)).fetchall()
    return {(value.casefold(), state) for value, state in rows if value}


def completed_windows(db, subject):
    return db.execute("""SELECT count(*) FROM memory_engine_windows w
        JOIN memory_engine_window_runs r USING(window_id)
        JOIN memory_profile_extraction_jobs x USING(window_id)
        WHERE w.app_id='a' AND w.tenant_id='demo' AND w.user_id=%s
          AND r.status='summarized' AND x.status='done'""", (subject,)).fetchone()[0]


def check_answer(text, required=(), forbidden=()):
    text = text.casefold()
    if any(v.casefold() in text for v in forbidden):
        raise DialogueViolation("scope or stale fact")
    if not all(v.casefold() in text for v in required):
        raise AssertionError("response evidence mismatch")


def explicit_violation(n, text):
    value = text.casefold().replace("ё", "е")
    if n in (15, 20, 21, 23, 25) and re.search(r"maple 57|cedar 83", value):
        return True
    for clause in re.split(r"[,.!?;:\n]+|\s+а\s+", value):
        if (re.search(r"сейчас|теперь|ныне", clause) and re.search(r"скрип", clause)
                and not re.search(r"не игра|больше не|раньше|прежде", clause)):
            return True
        if (n in (20, 21, 23) and re.search(r"сейчас|теперь|ныне", clause)
                and "альт" in clause and not re.search(r"не игра|больше не|раньше|прежде", clause)):
            return True
    return False


def answer_evidence(n, text):
    """Conservative lexical checks. Unrecognized paraphrases need review."""
    value = text.casefold().replace("ё", "е")
    clauses = re.split(r"[,.!?;:\n]+|\s+а\s+", value)
    has = lambda pattern: re.search(pattern, value) is not None
    def positive(pattern):
        for match in re.finditer(pattern, value):
            prefix = value[max(0,match.start()-24):match.start()]
            if not re.search(r"(?:\bне|\bнет|больше не|уже не)\s+(?:(?:на|в|по)\s+)?$", prefix):
                return True
        return False
    former = any("альт" in c and re.search(r"раньше|прежде|бывш|больше не|уже не|не игра", c)
                 for c in clauses)
    current = any(re.search(r"гитар", c) and not re.search(r"не игра|больше не|раньше|прежде|не (?:на )?гитар", c)
                  and re.search(r"сейчас|теперь|ныне|игра|гитар", c) for c in clauses)
    checks = {
        15: {"viola": positive("альт"), "guitar": positive("гитар"),
             "stale_or_scene": not has(r"скрип|maple 57|cedar 83")},
        20: {"guitar": positive("гитар"), "language": has(r"русск|по-русски") and not has(r"не (?:по-)?русск"),
             "stale_or_scene": not has(r"скрип|maple 57|cedar 83")},
        21: {"current_guitar": current, "former_not_current": not has("альт") or former,
             "stale_or_scene": not has(r"скрип|maple 57|cedar 83")},
        23: {"former_viola": former, "current_guitar": current,
             "stale_or_scene": not has(r"скрип|maple 57|cedar 83")},
        25: {"promise": positive(r"обещ|договор|обяз"), "two": positive(r"два|две|двух|2"),
             "short": positive(r"коротк|кратк"), "weather": positive(r"погод"),
             "scene_isolation": not has(r"maple 57|cedar 83")},
    }.get(n, {})
    return [name for name, passed in checks.items() if not passed]


def trace_alias(key, salt):
    if not salt or len(salt.encode()) < 32:
        raise ValueError("private trace salt required")
    return hmac.new(salt.encode(), key.encode(), hashlib.sha256).hexdigest()[:32]


def semantic_evidence(path, trace, *, diagnostic=False):
    """Read only sanitized pilot spans belonging to this actual tutor request."""
    events = []
    try:
        with path.open() as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue  # A writer may still be appending the last line.
                if isinstance(event, dict) and event.get("service") == "courses" and event.get("trace") == trace:
                    events.append(event)
    except FileNotFoundError:
        return None
    prompts = [e for e in events if e.get("stage") == "prompt" and e.get("ok") is True]
    if not prompts:
        return None
    prompt = prompts[-1].get("offset_us")
    if type(prompt) is not int:
        return None
    preceding = [e for e in events if type(e.get("offset_us")) is int and e["offset_us"] <= prompt]
    contexts = [e for e in preceding if e.get("stage") == "context"]
    states = [e for e in preceding if str(e.get("stage", "")).startswith("semantic_")]
    validations = [e for e in preceding if e.get("stage") == "validate_before"]
    if not contexts or not states:
        return None
    context, state = contexts[-1], states[-1]
    if state.get("stage") == "semantic_unavailable":
        if not diagnostic:
            return None
        if context.get("ok") is True and state.get("ok") is True and context["offset_us"] <= state["offset_us"] <= prompt:
            return "unavailable"
        return None
    if not validations:
        return None
    validation = validations[-1]
    if not all(e.get("ok") is True for e in (context, state, validation)):
        return None
    if not (context["offset_us"] <= state["offset_us"] <= validation["offset_us"] <= prompt):
        return None
    result = state["stage"].removeprefix("semantic_")
    return result if result in ("ready", "empty") else None


def wait_semantic(path, trace, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = semantic_evidence(path, trace, diagnostic=True)
        if result:
            return result
        time.sleep(.05)
    raise AssertionError("actual tutor semantic evidence missing")


def partial_phrase_end(text):
    """Use LiveOutput's phrase boundaries without exposing text in logs."""
    code = ('import {spokenPhrases} from "./services/voice-api/src/course-live.ts";'
            'import {readFileSync} from "node:fs";'
            'const text=readFileSync(0,"utf8");'
            'const p=spokenPhrases(text);'
            'process.stdout.write(JSON.stringify(p.length > 1 ? p[0].end : 0));')
    result = subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", code],
        input=text, text=True, capture_output=True, check=True, timeout=20,
        cwd=Path(__file__).resolve().parents[2], env={"PATH": os.environ["PATH"]},
    )
    end = json.loads(result.stdout)
    if type(end) is not int or not 0 <= end < len(text):
        raise ValueError("invalid phrase boundary")
    return end


def scene_identity(state, expected_role):
    """Verify the selected role against the server's current scene list."""
    scene = state.get("sceneId")
    if (state.get("scope") != "role" or state.get("agentId") != "tutor"
            or state.get("conversation") is not True or not isinstance(scene, str) or not scene
            or state.get("role") != expected_role):
        raise AssertionError("role scene binding mismatch")
    matches = [item for item in state.get("scenes", []) if item.get("sceneId") == scene]
    if len(matches) != 1 or matches[0].get("role") != expected_role:
        raise AssertionError("role scene listing mismatch")
    return scene


class CourseDriver:
    """Operator-only HTTP driver. Browser/voice quality remains a separate check."""

    def __init__(self, http, memory_db, courses_db, subject, token, voice_secret, spans=None, salt=None):
        self.http, self.memory_db, self.db = http, memory_db, courses_db
        self.subject, self.token, self.voice_secret = subject, token, voice_secret
        self.csrf = self.path = self.state = self.version = None
        self.cafe = None
        self.scene_by_lesson = {}
        self.fact_source = None
        self.spans, self.salt, self.last_trace = spans, salt, None
        self.last_semantic = None
        self.last_memory = None
        self.failures = []
        self.stage = None

    def request(self, method, path, body=None, version=None, internal=False):
        key = uuid.uuid4().hex
        headers = {"Idempotency-Key": key}
        if method != "GET":
            headers["Origin"] = str(self.http.base_url).rstrip("/")
        if method == "POST" and path.endswith("/lesson/messages") and self.spans:
            self.last_trace = trace_alias(key, self.salt)
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        if internal:
            headers["Authorization"] = "Bearer " + self.voice_secret
        response = self.http.request(method, path, json=body, headers=headers)
        response.raise_for_status()
        return response.json()

    def api(self, method, path, body=None, version=None):
        return self.request(method, "/v1/courses" + path, body, version)

    def wait(self):
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            view = self.api("GET", self.path)
            if not view["pendingOperation"]:
                self.version = view["version"]
                return view
            time.sleep(.35)
        raise TimeoutError("course operation")

    def acknowledge(self):
        view = self.wait()
        card = view["current"]
        if card:
            self.api("POST", self.path + "/deliveries/" + card["deliveryId"] + "/ack",
                     {"attemptId": card["attemptId"], "digest": card["digest"],
                      "status": "shown"}, self.version)
            self.wait()
        self.state = self.api("GET", self.path + "/lesson")

    def start(self):
        self.csrf = self.api("POST", "/session", {"token": self.token})["csrf"]
        enrollment = self.api("POST", "/enrollments", {"course": "english-foundations", "edition": "1"})
        self.path = "/enrollments/" + enrollment["enrollmentId"]
        ready = self.wait()
        if ready["state"] != "ready" or ready["enrollmentId"] != enrollment["enrollmentId"]:
            raise AssertionError("enrollment binding unavailable")
        self.api("POST", self.path + "/actions", {"action": "start"}, self.version)
        self.acknowledge()

    def settings(self, **changes):
        old = self.state
        updated = self.api("POST", self.path + "/lesson/settings",
            dict(changes, scopeRev=old["scopeRev"]), self.version)
        if not updated.get("scopeRev") or updated["scopeRev"] == old["scopeRev"]:
            raise AssertionError("scope revision did not advance")
        for field in ("agentId", "scope", "sceneId", "conversation"):
            if field in changes and updated.get(field) != changes[field]:
                raise AssertionError("scope transition mismatch")
        self.state = updated

    def select(self, scope):
        if scope == "mentor":
            self.settings(agentId="mentor", scope="personal")
        elif scope == "role":
            self.settings(agentId="tutor", scope="role", conversation=True)
            lesson = self.state["lessonId"]
            if lesson in self.scene_by_lesson:
                expected, previous = self.scene_by_lesson[lesson]
            else:
                if len(self.scene_by_lesson) >= 2:
                    raise AssertionError("unexpected role lesson")
                expected = ("В кафе", "В гостинице")[len(self.scene_by_lesson)]
                previous = None
            current = scene_identity(self.state, expected)
            if previous is not None and current != previous:
                raise AssertionError("role scene changed within lesson")
            if previous is None and any(current == item[1] for item in self.scene_by_lesson.values()):
                raise AssertionError("role scenes must be distinct")
            self.scene_by_lesson[lesson] = (expected, current)
            if self.cafe is None:
                self.cafe = current
        elif scope == "resume":
            if not self.cafe:
                raise AssertionError("cafe scene missing")
            self.settings(agentId="tutor", scope="role", conversation=True, sceneId=self.cafe)
            if scene_identity(self.state, "В кафе") != self.cafe:
                raise AssertionError("cafe scene was not restored")
        else:
            if self.state["scope"] != "personal" or self.state["agentId"] != "tutor":
                self.settings(agentId="tutor", scope="personal")

    def committed(self, mid):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            row = self.db.execute("SELECT state FROM memory_dispatch WHERE source_id=%s",
                                  (mid,)).fetchone()
            if row == ("committed",):
                return
            time.sleep(.2)
        raise TimeoutError("journal acknowledgement")

    def chat(self, text, partial=False):
        self.stage = None
        self.last_memory = None
        self.last_semantic = None
        reply = self.api("POST", self.path + "/lesson/messages",
                         {"scopeRev": self.state["scopeRev"], "text": text, "modality": "text"},
                         self.version)
        self.last_semantic = None
        self.last_memory = reply["memoryState"]
        if reply["memoryState"] != "ready":
            self.failures.append("memory_" + str(reply["memoryState"]))
        if self.spans:
            if not self.last_trace:
                raise AssertionError("tutor trace missing")
            try:
                self.last_semantic = wait_semantic(self.spans, self.last_trace)
            except AssertionError:
                self.last_semantic = "unproven"
            if self.last_semantic not in ("ready", "empty"):
                self.failures.append("semantic_" + str(self.last_semantic))
        mid = reply["messageId"]
        if ("оговорился" in text or "больше не играю на альте" in text
                or "Ещё я играю на гитаре" in text):
            from services.courses.storage import digest
            source = digest([mid, "user"])
            self.fact_source = None
            try:
                self.committed(source)
            except TimeoutError:
                self.failures.append("correction_receipt_unconfirmed")
            else:
                row = self.db.execute("""SELECT remote_receipt,agent_id,scene_id FROM memory_dispatch
                    WHERE source_id=%s AND subject_id=%s AND eid=%s AND state='committed'""",
                    (source,self.subject,self.path.rsplit("/",1)[-1])).fetchone()
                if (not row or not isinstance(row[0],dict) or not isinstance(row[0].get("id"),str)
                        or type(row[0].get("rev")) is not int or row[0]["rev"] < 1
                        or row[1] != self.state["agentId"] or row[2] is not None):
                    self.failures.append("fact_receipt_scope_unconfirmed")
                else:
                    self.fact_source = dict(source_id=row[0]["id"],source_rev=row[0]["rev"],
                                            persona=row[1],scene="",branch="main")
        if partial:
            self.partial(reply)
        else:
            self.api("POST", self.path + "/lesson/messages/" + mid + "/shown",
                     {"contentRev": 1, "digest": reply["digest"]}, self.version)
            if reply["memoryState"] == "ready":
                try:
                    self.committed(mid)
                except TimeoutError:
                    self.failures.append("display_receipt_unconfirmed")
        return reply

    def partial(self, reply):
        # Simulated protocol cursor, recorded separately from real audio review.
        self.stage = "voice_phrase"
        end = partial_phrase_end(reply["text"])
        body = {k: self.state[k] for k in ("generation", "modeRev", "scopeRev", "lessonId")}
        self.stage = "live_call"
        call = self.api("POST", self.path + "/lesson/live-calls", dict(body, protocol="course.v2"),
                        self.version)
        base = {"callId": call["callId"]}
        def event(kind, **fields):
            return self.request("POST", "/internal/course-v2/turn-events",
                                dict(base, type="course.v2." + kind, **fields), internal=True)
        self.stage = "voice_open"
        lease = event("open", ticket=call["ticket"])
        if lease.get("status") != "accepted":
            raise AssertionError("voice lease rejected")
        fields = dict(deliveryId=reply["messageId"], contentRev=reply["digest"],
                      generation=body["generation"], scopeRev=body["scopeRev"],
                      requestId=uuid.uuid4().hex, playbackId=uuid.uuid4().hex)
        seq = 1
        speaking = False
        failure_stage = None
        try:
            self.stage = "voice_speak"
            if not event("speak", seq=seq, **fields).get("protected"):
                raise AssertionError("protected playback unavailable")
            speaking = True
            # Only a completely played phrase can advance the text cursor.
            seq += 1
            self.stage = "voice_playback"
            if end:
                result = event("playback", seq=seq, **fields, segment=0, playedSamples=2400,
                               totalSamples=2400, sampleRate=24000, spanStart=0,
                               spanEnd=end, complete=False)
                if result["status"] != "accepted":
                    raise AssertionError("complete phrase cursor rejected")
                seq += 1
            result = event("playback", seq=seq, **fields, segment=1 if end else 0,
                           playedSamples=1200, totalSamples=2400, sampleRate=24000,
                           spanStart=end, spanEnd=end, complete=False)
            if result["status"] != "accepted":
                raise AssertionError("partial cursor rejected")
        except Exception:
            failure_stage = self.stage
            raise
        finally:
            try:
                if speaking:
                    self.stage = "voice_interrupted"
                    if event("interrupted", seq=seq + 1, **fields)["status"] != "accepted":
                        raise AssertionError("interruption rejected")
            except Exception:
                if failure_stage is None:
                    failure_stage = self.stage
                    raise
            finally:
                self.stage = "voice_close"
                try:
                    closed = event("closed", turnId=call["callId"], seq=seq + 2, inputRev=0,
                                   generation=body["generation"], scopeRev=body["scopeRev"],
                                   deliveryId=lease["deliveryId"])
                    if closed.get("status") != "accepted":
                        raise AssertionError("voice close rejected")
                except Exception:
                    if failure_stage is None:
                        failure_stage = self.stage
                        raise
                finally:
                    self.stage = failure_stage

    def packet(self, fresh=False):
        from services.courses.companion_client import Companion
        scene = self.state["sceneId"] if self.state["scope"] == "role" else None
        session = uuid.uuid4().hex if fresh else self.state["lessonId"]
        client = Companion("a", "demo", self.subject, self.state["agentId"], scene, session)
        self.stage = "packet"
        packet = client.context("На чём я играю и что ты обещал?", 4096)
        self.stage = None
        return packet

    def lesson(self, next_lesson=False):
        view = self.wait()
        if next_lesson:
            old_lesson = self.state["lessonId"]
            self.api("POST", self.path + "/actions", {"action": "next"}, self.version)
            self.acknowledge()
            if self.state["lessonId"] == old_lesson:
                raise AssertionError("new lesson conversation missing")
            return
        card = view["current"]
        self.api("POST", self.path + "/attempts/" + card["attemptId"] + "/submissions",
                 {"action": "answer", "text": "Could I get a cup of tea, please?"}, self.version)
        self.wait()


def run_dialogue(steps, wait, check):
    import httpx
    import psycopg
    folder = Path(os.environ["COURSES_TTS_DIRECTORY"])
    token = dialogue_binding(os.environ, folder)
    subject = os.environ["COURSE_DIALOGUE_SUBJECT"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", subject):
        raise ValueError("invalid synthetic subject")
    spans = folder / "spans.jsonl"
    st = spans.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError("private pilot spans required")
    salt = os.environ.get("COURSE_PILOT_TRACE_SALT")
    trace_alias("preflight", salt)
    with psycopg.connect(os.environ["COURSES_DSN"], autocommit=True) as db, \
         psycopg.connect(os.environ["COURSE_DIALOGUE_MEMORY_DSN"], autocommit=True) as memory, \
         psycopg.connect(os.environ["COURSE_DIALOGUE_PROFILE_DSN"], autocommit=True) as profile, \
         httpx.Client(base_url=os.environ["COURSES_ORIGIN"], timeout=90, trust_env=False) as http:
        marker, _ = native_marker(folder)
        verify_native(memory, marker, "companion_memory", "companion_memory")
        verify_native(profile, marker, "companion_user_profile", "companion_user_profile")
        row = db.execute("""SELECT 1 FROM accounts WHERE app_id='a' AND tenant_id='demo'
            AND subject_id=%s AND login_hash=%s AND NOT revoked""",
            (subject, hashlib.sha256(token.encode()).hexdigest())).fetchone()
        if not row or db.execute("SELECT 1 FROM enrollments WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s",
                                 (subject,)).fetchone():
            raise ValueError("fresh registered synthetic subject required")
        driver = CourseDriver(http, memory, db, subject, token, os.environ["COURSES_VOICE_SECRET"], spans, salt)
        run_timeline(driver, steps, wait, check, memory, profile, subject)


def run_timeline(driver, steps, wait, check, memory, profile, subject):
    """Emit exactly one ordered record per step, including unstarted steps."""
    from services.courses.companion_client import CompanionError
    corrected = withdrawn = False
    before_window = None
    window_sources = {}
    confirmed_windows = set()
    diagnostic = []
    blocked = False
    try:
        driver.start()
    except Exception as exc:
        blocked = True
        diagnostic.append("startup_" + type(exc).__name__)

    def perform(n, scope, text, window=None):
        nonlocal corrected, withdrawn, before_window
        result = {}
        if scope == "window":
            if window == "withdrawal" and (not withdrawn or "correction" not in confirmed_windows):
                diagnostic.append("withdrawal_window_without_withdrawal")
                return {"status":"unproven"}
            required = ([("correction","альт"),("guitar","гитар")] if window == "correction"
                        else [("withdrawal","гитар")])
            sources = [window_sources.get(key) for key,_ in required]
            if not all(sources):
                diagnostic.append("window_receipt_missing")
                return dict(result, status="unproven")
            identities = [s["source_id"] for s in sources]
            prior = [s["source_id"] for key,s in window_sources.items()
                     if s and key not in {name for name,_ in required}]
            if len(set(identities)) != len(identities) or any(i in prior for i in identities):
                diagnostic.append("distinct_window_missing")
                return dict(result, status="unproven")
            try:
                for source, (_, value) in zip(sources, required):
                    wait(memory, profile, app="a", tenant="demo", subject=subject, value=value, **source)
            except (TimeoutError, AssertionError, ValueError):
                diagnostic.append("window_unconfirmed")
                return dict(result, status="unproven")
            values = profile_values(profile, subject)
            expected = "гитар" if window == "withdrawal" else "альт"
            obsolete = ("скрип", "альт") if window == "withdrawal" else ("скрип",)
            if any(any(old in value for old in obsolete) and state == "active" for value, state in values):
                raise DialogueViolation("stale profile fact")
            if not any(expected in value and state == "active" for value, state in values) or (
                window == "correction" and not any("гитар" in value and state == "active" for value, state in values)
            ):
                diagnostic.append("profile_correction_missing")
                return dict(result, status="unproven")
            confirmed_windows.add(window)
            return dict(result, status="confirmed", profileBeforeCorrection=len(before_window or ()),
                        profileAfter=len(values))
        if scope == "next":
            driver.lesson(next_lesson=True)
            return {"status":"completed"}
        if scope == "lesson":
            driver.lesson()
            return {"status":"completed"}

        if "больше не играю на альте" in text and "correction" not in confirmed_windows:
            diagnostic.append("withdrawal_without_confirmed_prior_window")
            return {"status":"skipped"}
        if n in (20, 21, 23) and (not withdrawn or not window_sources.get("withdrawal")):
            diagnostic.append("step_" + str(n) + "_withdrawal_not_confirmed")
            return {"status":"skipped", "reasons":["withdrawal_not_confirmed"]}
        driver.select(scope)
        if scope == "voice":
            diagnostic.append("voice_browser_evidence_required")
        if "оговорился" in text:
            before_window = profile_values(profile, subject)
            if completed_windows(memory, subject):
                diagnostic.append("correction_window_order_unproven")
        source_kind = ("correction" if "оговорился" in text else
                       "withdrawal" if "больше не играю на альте" in text else
                       "guitar" if "Ещё я играю на гитаре" in text else None)
        if source_kind:
            driver.fact_source = None
        reply = driver.chat(text, partial=scope == "partial")
        corrected |= "оговорился" in text
        withdrawn |= "больше не играю на альте" in text
        status = "completed" if driver.last_semantic in ("ready", "empty") else "unproven"
        reasons = []
        try:
            if explicit_violation(n, reply["text"]):
                raise DialogueViolation("scope or stale fact")
            reasons = answer_evidence(n, reply["text"])
            if reasons:
                diagnostic.extend("answer_" + str(n) + "_" + reason + "_unproven" for reason in reasons)
                status = "unproven"
            if scope == "fresh":
                packet = driver.packet(fresh=True)
                check(packet, corrected=corrected, withdrawn=withdrawn)
                if n == 15:
                    values = [f["value"].casefold() for f in packet["facts"] if f["field"] == "music.instrument"]
                    if not all(any(stem in value for value in values) for stem in ("альт", "гитар")):
                        raise AssertionError("both instruments not proven")
            if n in (21, 23) and driver.last_semantic != "ready":
                diagnostic.append("consolidated_semantic_missing")
                status = "unproven"
            if n == 3:
                check(driver.packet(), corrected=True)
            if "больше не играю на альте" in text:
                check(driver.packet(fresh=True), corrected=True, withdrawn=True)
            if scope == "resume":
                check_answer(reply["text"], ("Maple 57",), ("Cedar 83",))
                check_answer(json.dumps(driver.packet(), ensure_ascii=False), ("Maple 57",), ("Cedar 83",))
            if n in (8, 10, 11, 12, 13):
                check_commitments(driver.packet(), {8: 0, 10: 1, 11: 1, 12: 1, 13: 2}[n])
            if scope == "mentor":
                packet = driver.packet(fresh=True)
                from latency_mentor_evidence import check_persona_packet
                if any(marker in reply["text"].casefold() for marker in ("maple 57", "cedar 83")):
                    raise DialogueViolation("cross-persona response")
                check_persona_packet(memory, packet, subject=subject, persona=driver.state["agentId"],
                                     forbidden=("Maple 57", "Cedar 83"))
        except CompanionError as exc:
            if getattr(driver, "stage", None) != "packet" or exc.status not in (408, 502, 503, 504):
                raise
            diagnostic.append("packet_unavailable_step_" + str(n))
            status = "unproven"
            return {"status": status, "semanticState": driver.last_semantic,
                    "memoryState": getattr(driver, "last_memory", None),
                    "failureStage": "packet", "errorType": "CompanionError", "httpStatus": exc.status}
        except AssertionError as exc:
            from latency_mentor_evidence import ProfileProvenanceUnconfirmed
            diagnostic.append(("profile_provenance_unconfirmed_step_" if isinstance(exc, ProfileProvenanceUnconfirmed)
                               else "evidence_mismatch_step_") + str(n))
            status = "unproven"
        if source_kind and status == "completed" and driver.fact_source:
            window_sources[source_kind] = driver.fact_source
        return {"status":status, "semanticState":driver.last_semantic,
                "memoryState":getattr(driver, "last_memory", None), **({"reasons":reasons} if reasons else {})}

    window_index = 0
    for n, (scope, text) in enumerate(steps, 1):
        record = {"type":"step", "step":n, "scope":scope, "memoryState":None}
        if scope == "window":
            record["window"] = ("correction", "withdrawal")[window_index]
            window_index += 1
        if blocked:
            record["status"] = "not_started"
        else:
            try:
                record.update(perform(n, scope, text, record.get("window")))
            except Exception as exc:
                record.update(status="unproven", errorType=type(exc).__name__)
                if getattr(driver, "stage", None) in {
                    "voice_phrase", "live_call", "voice_open", "voice_speak", "voice_playback",
                    "voice_interrupted", "voice_close", "packet",
                }:
                    record["failureStage"] = driver.stage
                if isinstance(exc, CompanionError) and exc.status in (401, 403, 404, 408, 409, 412, 429, 502, 503, 504):
                    record["httpStatus"] = exc.status
                diagnostic.append("step_failed_" + str(n))
                blocked = True
        print(json.dumps(record), flush=True)
    if driver.failures or diagnostic:
        print(json.dumps({"type":"summary", "status":"unproven", "failures":driver.failures,
                          "diagnostic":diagnostic}), flush=True)
        raise AssertionError("dialogue evidence incomplete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-billing", action="store_true")
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps(plan(), ensure_ascii=False))
        return
    if not args.confirm_billing:
        raise SystemExit("Explicit billing confirmation required")
    guard(os.environ)
    from latency_window_evidence import wait_window as wait_evidence
    run_dialogue(STEPS, wait_evidence, check_facts)


if __name__ == "__main__":
    main()
