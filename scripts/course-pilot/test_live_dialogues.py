import json
import os
import socket
import tempfile
import hashlib
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from latency_dialogues import (
    STEPS, CourseDriver, DialogueViolation, answer_evidence, check_answer, check_commitments, check_facts, guard, plan,
    profile_values, wait_window, semantic_evidence, trace_alias, wait_semantic,
    verify_native,
)


def source(name):
    return dict(source_id=name,source_rev=1,persona="tutor",scene="",branch="main")


def test_plan_is_offline_and_covers_scopes():
    p = plan()
    assert p["messages"] == sum(bool(t) and s != "lesson" for s, t in STEPS)
    assert p["gradedSubmissions"] == 1
    assert p["maxTutorDispatches"] == 2 * p["messages"]
    assert p["maxTutorMicroUsd"] == 44000 * p["messages"]
    assert {"personal", "role", "resume", "mentor", "fresh", "partial",
            "lesson", "next", "window"} <= {s for s, _ in STEPS}
    windows = [i for i, (scope, _) in enumerate(STEPS) if scope == "window"]
    correction = next(i for i, (_, t) in enumerate(STEPS) if "оговорился" in t)
    withdrawal = next(i for i, (_, t) in enumerate(STEPS) if "больше не играю" in t)
    assert correction < windows[0] < withdrawal < windows[1]
    assert STEPS[0][0] == "personal"
    assert all("запомни" not in t.lower() for _, t in STEPS)
    text = " ".join(t for _, t in STEPS)
    assert all(w in text for w in ("скрипк", "альт", "гитар"))


def test_dialogue_campaign_is_closed_and_canonical(monkeypatch, tmp_path):
    from latency_campaign import campaign, directory

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert campaign({}) == "dialogue1"
    assert directory({"COURSES_DIALOGUE_CAMPAIGN": "dialogue2"}) == (
        tmp_path / ".local/share/persea-tts-pilot/ll5/dialogue2")
    assert directory({"COURSES_DIALOGUE_CAMPAIGN": "dialogue3"}).name == "dialogue3"
    for name in ("../dialogue1", "/tmp/dialogue2", "dialogue4", ""):
        with pytest.raises(ValueError):
            directory({"COURSES_DIALOGUE_CAMPAIGN": name})


@pytest.mark.parametrize("status,continues", [(503, True), (408, True), (403, False), (409, False), (412, False)])
def test_optional_packet_only_allows_transient_failure(capsys, status, continues):
    import latency_dialogues as mod
    from services.courses.companion_client import CompanionError

    class Driver:
        failures = []
        last_semantic = "ready"
        stage = None
        def start(self): pass
        def select(self, scope): pass
        def chat(self, text, **kwargs):
            self.stage = None
            return {"text": "synthetic"}
        def packet(self, **kwargs):
            self.stage = "packet"
            raise CompanionError(status)

    steps = [("fresh", "first"), ("personal", "second")]
    with pytest.raises(AssertionError):
        mod.run_timeline(Driver(), steps, None, lambda *a, **kw: None, None, None, "synthetic")
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[0]["failureStage"] == "packet"
    assert records[0]["errorType"] == "CompanionError" and records[0]["httpStatus"] == status
    assert records[1]["status"] == ("completed" if continues else "not_started")
    if continues:
        from latency_dialogue_run import decode_result
        output = b"\n".join(json.dumps(r).encode() for r in records)
        result = decode_result(output, b"AssertionError: dialogue evidence incomplete", 1, steps)
        assert not result["valid"] and result["records"][0]["httpStatus"] == status


def test_guard_rejects_unisolated_execution(monkeypatch):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        monkeypatch.setattr(Path, "home", lambda: Path(tmp).resolve())
        folder = Path(tmp).resolve() / ".local/share/persea-tts-pilot/ll5/dialogue1"
        (folder / "memory").mkdir(parents=True)
        folder.chmod(0o700)
        (folder / "memory").chmod(0o700)
        config = folder / "memory/client.json"
        config.write_text(json.dumps({"a": {"tenant": "demo", "memory": "http://127.0.0.1:19942",
            "agent": "http://127.0.0.1:19944", "operator": "http://127.0.0.1:19945"}}))
        config.chmod(0o600)
        env = {"COURSES_TTS_ISOLATED": "1", "COURSES_TTS_PILOT": "synthetic",
            "COURSES_MV_TEST": "1", "COURSES_DIALOGUE_APPROVED": "1",
            "LATENCY_ARM": "D", "LIVE_VERSION": "candidate",
            "COURSES_ORIGIN": "http://127.0.0.1:19950",
            "COURSES_DSN": "postgresql://companion_courses:p@127.0.0.1:19949/companion_courses",
            "COURSE_DIALOGUE_MEMORY_DSN": "postgresql://companion_memory:p@127.0.0.1:20449/companion_memory",
            "COURSE_DIALOGUE_PROFILE_DSN": "postgresql://companion_user_profile:p@127.0.0.1:20449/companion_user_profile",
            "COURSES_TTS_DIRECTORY": str(folder), "COURSES_COMPANION_CONFIG": str(config),
            "COURSE_DIALOGUE_SUBJECT": "synthetic", "COURSE_DIALOGUE_LOGIN_FILE": str(folder / "credentials/synthetic.token")}
        (folder / "credentials").mkdir(mode=0o700)
        login = folder / "credentials/synthetic.token"
        login.write_text("synthetic-token")
        login.chmod(0o600)
        plan = {"run": "synthetic-run", "slots": [{"slot": str(uuid.uuid4()), "subject": "synthetic",
            "arm": "D", "phase": "long_dialogue", "run": "synthetic-run"},
            {"slot": str(uuid.uuid4()), "subject": "synthetic", "arm": "A", "phase": "long_dialogue", "run": "synthetic-run"}]}
        planfile = folder / "plan.json"
        planfile.write_text(json.dumps(plan))
        planfile.chmod(0o600)
        sealfile = folder / "seal.json"
        sealfile.write_text(json.dumps({"config": {"plan.json": hashlib.sha256(planfile.read_bytes()).hexdigest()}}))
        sealfile.chmod(0o600)
        native = folder / "native-pg"
        (native / "data").mkdir(parents=True, mode=0o700)
        native.chmod(0o700)
        marker = {"data": str(native / "data"), "port": 20449, "pid": os.getpid(), "version": 17}
        files = {native / ".provisioned": json.dumps(marker),
                 native / "credentials.json": json.dumps({"memory": env["COURSE_DIALOGUE_MEMORY_DSN"],
                     "user-profile": env["COURSE_DIALOGUE_PROFILE_DSN"]}),
                 native / "data/postmaster.pid": f"{os.getpid()}\n{native / 'data'}\n0\n20449\n"}
        for path, contents in files.items():
            path.write_text(contents)
            path.chmod(0o600)
        with pytest.raises(ValueError):
            guard({})
        (folder / "control.sock").touch()
        with pytest.raises(ValueError):
            guard(env)
        (folder / "control.sock").unlink()
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(folder / "control.sock"))
            guard(env)
            moved = folder.with_name("dialogue-other")
            folder.rename(moved)
            folder.symlink_to(moved, target_is_directory=True)
            with pytest.raises(ValueError):
                guard(env)
            folder.unlink()
            moved.rename(folder)
            for key, value in (("COURSE_DIALOGUE_SUBJECT", "other"),
                               ("COURSE_DIALOGUE_LOGIN_FILE", str(folder / "credentials/other.token"))):
                with pytest.raises(ValueError):
                    guard(dict(env, **{key: value}))
            login.chmod(0o644)
            with pytest.raises(ValueError):
                guard(env)
            login.chmod(0o600)
            login.rename(login.with_suffix(".saved"))
            login.symlink_to(login.with_suffix(".saved"))
            with pytest.raises(ValueError):
                guard(env)
            login.unlink()
            login.with_suffix(".saved").rename(login)
            login.rename(login.with_suffix(".saved"))
            os.mkfifo(login, 0o600)
            with pytest.raises(ValueError):
                guard(env)
            login.unlink()
            login.with_suffix(".saved").rename(login)
            config.rename(config.with_suffix(".saved"))
            config.symlink_to(config.with_suffix(".saved"))
            with pytest.raises(ValueError):
                guard(env)
            config.unlink()
            config.with_suffix(".saved").rename(config)
            planfile.write_text(json.dumps(dict(plan, slots=[])))
            with pytest.raises(ValueError):
                guard(env)
            planfile.write_text(json.dumps(plan))
            with pytest.raises(ValueError):
                guard(dict(env, COURSE_DIALOGUE_MEMORY_DSN=env["COURSE_DIALOGUE_MEMORY_DSN"].replace(":p@", ":other@")))
            credentials = native / "credentials.json"
            credentials.chmod(0o644)
            with pytest.raises(ValueError):
                guard(env)
            credentials.chmod(0o600)
            saved = native / "saved.json"
            credentials.rename(saved)
            credentials.symlink_to(saved)
            with pytest.raises(ValueError):
                guard(env)
            credentials.unlink()
            saved.rename(credentials)
            marker_path = native / ".provisioned"
            marker_path.write_text(json.dumps(dict(marker, port=19939)))
            with pytest.raises(ValueError):
                guard(env)
            marker_path.write_text(json.dumps(marker))
            pidfile = native / "data/postmaster.pid"
            pidfile.write_text(f"1\n{native / 'data'}\n0\n20449\n")
            with pytest.raises(ValueError):
                guard(env)
            pidfile.write_text(files[pidfile])
            for key, value in (
                ("COURSES_ORIGIN", "http://example.org:19950"),
                ("COURSES_TTS_PILOT", "real"),
                ("COURSES_DSN", env["COURSES_DSN"] + "?sslmode=disable"),
                ("COURSES_DSN", env["COURSES_DSN"].replace("19949", "19849")),
                ("COURSES_DSN", env["COURSES_DSN"].replace("/companion_courses", "/companion_courses_d")),
                ("COURSES_DSN", env["COURSES_DSN"].replace("companion_courses:p@", "other:p@")),
                ("COURSE_DIALOGUE_MEMORY_DSN", env["COURSE_DIALOGUE_MEMORY_DSN"].replace("20449", "19839")),
                ("COURSE_DIALOGUE_MEMORY_DSN", env["COURSE_DIALOGUE_MEMORY_DSN"].replace("20449", "19939")),
                ("COURSE_DIALOGUE_PROFILE_DSN", env["COURSE_DIALOGUE_PROFILE_DSN"].replace("20449", "19939")),
                ("COURSES_LATENCY_DRY", "1"),
                ("COURSES_LATENCY_DRY_DIR", "dry2"),
                ("COURSES_LATENCY_NATIVE_MEMORY", "1"),
                ("COURSES_COMPANION_CONFIG", str(folder / "other.json")),
            ):
                with pytest.raises(ValueError):
                    guard(dict(env, **{key: value}))
            config_a = folder / "memory/client-A.json"
            config_a.write_text(json.dumps({"a": {"tenant": "demo", "memory": "http://127.0.0.1:19742",
                "agent": "http://127.0.0.1:19944", "operator": "http://127.0.0.1:19945"}}))
            config_a.chmod(0o600)
            arm_a = dict(env, LATENCY_ARM="A", LIVE_VERSION="base",
                COURSES_ORIGIN="http://127.0.0.1:19750",
                COURSES_DSN="postgresql://companion_courses:p@127.0.0.1:19749/companion_courses",
                COURSES_COMPANION_CONFIG=str(config_a))
            guard(arm_a)
            for dsn in (
                arm_a["COURSES_DSN"].replace("/companion_courses", "/companion_courses_a"),
                arm_a["COURSES_DSN"].replace("19749", "19949"),
                arm_a["COURSES_DSN"] + "?host=example.org",
            ):
                with pytest.raises(ValueError):
                    guard(dict(arm_a, COURSES_DSN=dsn))


def test_native_backend_must_belong_to_marked_postmaster(monkeypatch):
    class DB:
        def __init__(self, row):
            self.row = row
        def execute(self, sql):
            assert "pg_backend_pid()" in sql
            return SimpleNamespace(fetchone=lambda: self.row)
    monkeypatch.setattr("latency_dialogues.subprocess.run", lambda *a, **kw:
                        SimpleNamespace(stdout=" 12345\n"))
    marker = {"pid": 12345}
    verify_native(DB(("companion_memory", "companion_memory", 42, 20449)), marker,
                  "companion_memory", "companion_memory")
    for row in (("other", "companion_memory", 42, 20449),
                ("companion_memory", "other", 42, 20449),
                ("companion_memory", "companion_memory", 42, 19939)):
        with pytest.raises(ValueError):
            verify_native(DB(row), marker, "companion_memory", "companion_memory")
    with pytest.raises(ValueError):
        verify_native(DB(("companion_memory", "companion_memory", 42, 20449)),
                      {"pid": 54321}, "companion_memory", "companion_memory")


def test_facts_and_commitments_fail_closed():
    def packet(values):
        return {"facts": [{"field": "music.instrument", "value": v} for v in values],
                "coverage": {"semantic": "ready"}}
    check_facts(packet(["альте", "гитаре"]), corrected=True)
    check_facts(packet(["гитаре"]), corrected=True, withdrawn=True)
    with pytest.raises(DialogueViolation):
        check_facts(packet(["скрипке", "альте"]), corrected=True)
    with pytest.raises(DialogueViolation):
        check_facts(packet(["альте"]), withdrawn=True)
    check_commitments({"commitments": [{"current": True, "promised": 2, "fulfilled": 1}]}, 1)
    with pytest.raises(DialogueViolation):
        check_commitments({"commitments": [{"current": True, "promised": 2, "fulfilled": 2}]}, 1)
    with pytest.raises(DialogueViolation):
        check_answer("Maple 57 and Cedar 83", ("Maple 57",), ("Cedar 83",))


def test_window_requires_matching_source_and_profile():
    seen = []
    class DB:
        def execute(self, sql, params):
            seen.append(params)
            return SimpleNamespace(fetchall=lambda: [("summarized", "done")])
    assert wait_window(DB(), "a", "synthetic", "source", timeout=1) == 1
    assert seen == [("a", "synthetic", "source")]


@pytest.mark.skipif(os.getenv("COURSES_FEEDBACK_TEST") != "1", reason="isolated Courses PG required")
def test_window_and_profile_queries_on_postgres(monkeypatch):
    from services.courses.storage import connect
    with connect() as db:
        db.execute("""CREATE TEMP TABLE memory_engine_windows(window_id text,app_id text,tenant_id text,user_id text);
            CREATE TEMP TABLE memory_engine_window_runs(window_id text,status text);
            CREATE TEMP TABLE memory_profile_extraction_jobs(window_id text,status text);
            CREATE TEMP TABLE memory_engine_window_members(window_id text,job_id text);
            CREATE TEMP TABLE memory_engine_jobs(job_id text,source_id text);
            CREATE TEMP TABLE user_profile_claims(claim_id text,app_id text,tenant_id text,user_id text,current_revision int);
            CREATE TEMP TABLE user_profile_claim_revisions(claim_id text,revision int,fact jsonb,state text);
            INSERT INTO memory_engine_windows VALUES('w','a','demo','u');
            INSERT INTO memory_engine_window_runs VALUES('w','summarized');
            INSERT INTO memory_profile_extraction_jobs VALUES('w','done');
            INSERT INTO memory_engine_window_members VALUES('w','j');
            INSERT INTO memory_engine_jobs VALUES('j','source');
            INSERT INTO user_profile_claims VALUES('c','a','demo','u',1);
            INSERT INTO user_profile_claim_revisions VALUES('c',1,'{"field":"music.instrument","value":"гитаре"}','active')""")
        assert wait_window(db, "a", "u", "source", timeout=1) == 1
        assert profile_values(db, "u") == {("гитаре", "active")}
        monkeypatch.setattr("latency_dialogues.time.sleep", lambda _: None)
        with pytest.raises(TimeoutError):
            wait_window(db, "a", "u", "other", timeout=.01)


def test_chat_uses_courses_receipt_and_never_direct_memory_write():
    calls = []
    d = CourseDriver(None, None, None, "synthetic", "", "")
    d.path, d.state, d.version = "/enrollments/e", {"scopeRev": "r"}, 1
    def api(method, path, body, version):
        calls.append((method, path, body))
        if path.endswith("/messages"):
            return {"messageId": "m", "digest": "d", "memoryState": "ready"}
        return {}
    d.api = api
    d.committed = lambda mid: calls.append(("committed", mid, None))
    d.chat("Обычная реплика")
    assert calls[0][1].endswith("/lesson/messages")
    assert calls[1][1].endswith("/messages/m/shown")
    assert calls[2] == ("committed", "m", None)


def test_semantic_evidence_requires_actual_correlated_validated_prompt(tmp_path):
    path = tmp_path / "spans.jsonl"
    trace = trace_alias("first-key", "s" * 32)
    assert trace != trace_alias("second-key", "s" * 32)
    with pytest.raises(ValueError):
        trace_alias("key", "short")

    def event(stage, offset, **changes):
        return dict(service="courses", trace=trace, stage=stage, offset_us=offset, ok=True) | changes

    def write(events):
        path.write_text("\n".join(json.dumps(e) for e in events) + "\n{partial")

    good = [event("context", 1), event("semantic_ready", 2),
            event("validate_before", 3), event("prompt", 4)]
    write(good)
    assert semantic_evidence(path, trace) == "ready"
    assert wait_semantic(path, trace, timeout=.1) == "ready"
    for bad in (
        good[:-1],
        [good[0], event("semantic_unavailable", 2), *good[2:]],
        [good[0], event("semantic_ready", 2, trace="other"), *good[2:]],
        [*good[:2], event("validate_before", 3, ok=False), good[3]],
        [good[0], event("semantic_ready", 5), *good[2:]],
        [*good[:2], event("validate_before", 3, service="memory"), good[3]],
    ):
        write(bad)
        assert semantic_evidence(path, trace) is None
    write([good[0], event("semantic_empty", 2), *good[2:]])
    assert semantic_evidence(path, trace) == "empty"


def test_real_message_key_is_bound_to_trace():
    seen = []
    class HTTP:
        base_url = "http://127.0.0.1:12345"
        def request(self, method, path, **kwargs):
            seen.append(kwargs["headers"]["Idempotency-Key"])
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {})
    driver = CourseDriver(HTTP(), None, None, "synthetic", "", "", Path("spans"), "s" * 32)
    driver.request("POST", "/enrollments/e/lesson/messages", {})
    assert driver.last_trace == trace_alias(seen[0], "s" * 32)


@pytest.mark.skipif(os.getenv("COURSES_FEEDBACK_TEST") != "1", reason="isolated Courses PG required")
@pytest.mark.parametrize("change,status", [("scope", 412), ("grant", 403), ("source", 412)])
def test_generation_race_never_releases_stale_answer(monkeypatch, change, status):
    import httpx
    from services.courses.tests.test_feedback_delivery import grade
    from services.courses.interaction import messages
    from services.courses.http.auth import hashed
    from services.courses.storage import connect, uid

    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    c, path, _, token = grade(False)
    lesson = path + "/lesson"
    state = c.get(lesson)
    state = c.post(lesson + "/settings", {"scope": "personal", "scopeRev": state["scopeRev"]},
                   c.get(path)["version"])
    version = c.get(path)["version"]
    valid = [True]
    class Memory:
        def context(self, _):
            return {"packet_id": "synthetic"}
        def valid(self, _):
            return valid[0]
    class Style:
        def result(self, timeout):
            return {}
    def provider(*args, **kwargs):
        # Change authority after the request was authorized, before its reply.
        if change == "source":
            valid[0] = False
        else:
            with connect() as db:
                if change == "scope":
                    db.execute("UPDATE lesson_sessions SET scope_rev=%s WHERE eid=%s",
                               (uid(), path.rsplit("/", 1)[-1]))
                else:
                    db.execute("UPDATE accounts SET grants='{}' WHERE login_hash=%s", (hashed(token),))
        return httpx.Response(200, request=httpx.Request("POST", "http://127.0.0.1/"),
            json={"choices": [{"message": {"content": json.dumps({"text": "Hello.", "kind": "reply"})}}]})
    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    monkeypatch.setattr(messages, "contact", lambda *_: Memory())
    monkeypatch.setattr(messages, "_style", lambda _: Style())
    monkeypatch.setattr(messages, "enqueue", lambda *_a, **_kw: "pending")
    monkeypatch.setattr(messages, "memory_state", lambda *_: "ready")
    monkeypatch.setattr(messages, "_settle_card", lambda *_: None)
    monkeypatch.setattr(messages, "pump", lambda *_: True)
    monkeypatch.setattr(messages, "_post", provider)
    c.post(lesson + "/messages", {"text": "Hello", "scopeRev": state["scopeRev"], "modality": "text"},
           version, status=status)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM lesson_messages WHERE eid=%s AND ciphertext IS NOT NULL",
                          (path.rsplit("/", 1)[-1],)).fetchone() == (0,)


def test_driver_origin_binding_and_scope_contract():
    import httpx
    seen = []
    state = {"scopeRev": "r1", "scope": "personal", "agentId": "tutor"}
    def handle(request):
        nonlocal state
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, path, body, dict(request.headers)))
        if request.method == "POST":
            assert request.headers.get("origin") == "http://localhost:8123"
            assert request.headers.get("idempotency-key")
            if not path.endswith("/session"):
                assert request.headers.get("x-csrf-token") == "csrf"
                if not path.endswith("/enrollments"):
                    assert request.headers.get("if-match") == '"7"'
        if path.endswith("/session"):
            result = {"csrf": "csrf"}
        elif path.endswith("/enrollments"):
            result = {"enrollmentId": "e", "version": 5, "state": "provisioning"}
        elif path.endswith("/enrollments/e"):
            result = {"enrollmentId": "e", "version": 7, "state": "ready", "pendingOperation": None, "current": None}
        elif path.endswith("/actions"):
            assert body == {"action": "start"}
            result = {}
        elif path.endswith("/lesson/settings"):
            assert body["scopeRev"] == state["scopeRev"]
            state = {**state, **body, "scopeRev": "r2"}
            result = state
        elif path.endswith("/lesson"):
            result = state
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=result)
    with httpx.Client(base_url="http://localhost:8123", transport=httpx.MockTransport(handle)) as http:
        driver = CourseDriver(http, None, None, "synthetic", "token", "voice")
        driver.start()
        assert driver.version == 7
        driver.settings(agentId="mentor", scope="personal")
        assert driver.state["agentId"] == "mentor"
    paths = [x[1] for x in seen]
    assert paths.index("/v1/courses/enrollments/e") < paths.index("/v1/courses/enrollments/e/actions")
    assert paths[-1] == "/v1/courses/enrollments/e/lesson/settings"


def test_driver_rejects_unready_binding_and_wrong_scope():
    d = CourseDriver(None, None, None, "synthetic", "", "")
    def api(method, path, body=None, version=None):
        if path == "/session": return {"csrf": "x"}
        if path == "/enrollments": return {"enrollmentId": "e"}
        if method == "GET": return {"enrollmentId": "e", "version": 3, "state": "unavailable", "pendingOperation": None}
        raise AssertionError("start must not be sent")
    d.api = api
    with pytest.raises(AssertionError, match="binding unavailable"):
        d.start()
    d.state = {"scopeRev": "old"}
    d.api = lambda *a: {"scopeRev": "new", "scope": "role"}
    with pytest.raises(AssertionError, match="scope transition mismatch"):
        d.settings(scope="personal")


def test_unavailable_semantics_remains_unproven(tmp_path):
    path = tmp_path / "spans"
    trace = "abc"
    events = [dict(service="courses", trace=trace, stage=stage, offset_us=n, ok=True)
              for n, stage in enumerate(("context", "semantic_unavailable", "prompt"), 1)]
    path.write_text("\n".join(map(json.dumps, events)))
    assert semantic_evidence(path, trace) is None
    assert semantic_evidence(path, trace, diagnostic=True) == "unavailable"
    assert semantic_evidence(path, "other") is None


def test_role_scene_identity_rejects_wrong_role_and_missing_listing():
    from latency_dialogues import scene_identity
    state = {"scope":"role","agentId":"tutor","conversation":True,"sceneId":"cafe-id",
             "role":"В кафе","scenes":[{"sceneId":"cafe-id","role":"В кафе"}]}
    assert scene_identity(state,"В кафе")=="cafe-id"
    for bad in (dict(state,role="В гостинице"),dict(state,scenes=[]),
                dict(state,agentId="mentor"),dict(state,conversation=False),
                dict(state,scenes=[{"sceneId":"cafe-id","role":"В гостинице"}])):
        with pytest.raises(AssertionError):
            scene_identity(bad,"В кафе")


def test_role_selection_and_resume_require_distinct_exact_scenes():
    class Driver(CourseDriver):
        def __init__(self):
            super().__init__(None,None,None,"synthetic","token","secret")
            self.state={"lessonId":"cafe"}
            self.wrong=False
        def settings(self,**changes):
            lesson=self.state["lessonId"]
            role="В кафе" if lesson=="cafe" else "В гостинице"
            scene=changes.get("sceneId") or ("cafe-id" if lesson=="cafe" or self.wrong else "hotel-id")
            if changes.get("sceneId")=="cafe-id":
                role="В кафе"
            self.state.update(agentId="tutor",scope="role",conversation=True,sceneId=scene,role=role,
                              scenes=[{"sceneId":scene,"role":role}])
    d=Driver()
    d.select("role")
    d.select("role")
    d.state["lessonId"]="hotel"
    d.wrong=True
    with pytest.raises(AssertionError):
        d.select("role")
    d.wrong=False
    d.select("role")
    assert d.state["sceneId"]=="hotel-id"
    d.select("resume")
    assert d.state["sceneId"]=="cafe-id"


def test_timeline_stdout_has_one_ordered_record_per_step(monkeypatch,capsys):
    import latency_dialogues as mod
    class Driver:
        def __init__(self):
            self.failures=[]
            self.fact_source=None
            self.last_semantic=None
            self.withdrawn=False
            self.state={"agentId":"mentor"}
            self.calls=[]
        def start(self): pass
        def select(self,scope): self.calls.append(scope)
        def lesson(self,**kwargs): pass
        def chat(self,text,**kwargs):
            self.last_semantic="empty" if not self.calls[:-1] else "ready"
            if "оговорился" in text: self.fact_source=source("corrected")
            if "Ещё я играю на гитаре" in text: self.fact_source=source("guitar")
            if "больше не играю на альте" in text:
                self.fact_source=source("withdrawn")
                self.withdrawn=True
            return {"text":"synthetic"}
        def packet(self,**kwargs): return {"commitments":[],"facts":[
            {"field":"music.instrument","value":"альт"},{"field":"music.instrument","value":"гитара"}]}
    d=Driver()
    monkeypatch.setattr(mod,"profile_values",lambda *a:
        {("гитаре","active")} if d.withdrawn else {("альте","active"),("гитаре","active")})
    monkeypatch.setattr(mod,"completed_windows",lambda *a:0)
    monkeypatch.setattr(mod,"check_answer",lambda *a:None)
    monkeypatch.setattr(mod,"check_commitments",lambda *a:None)
    import latency_mentor_evidence
    monkeypatch.setattr(latency_mentor_evidence,"check_persona_packet",lambda *a,**kw: {})
    monkeypatch.setattr(mod,"answer_evidence",lambda *a:[])
    # The voice checkpoint is deliberately an external evidence requirement.
    steps=STEPS
    proofs=[]
    mod.run_timeline(d,steps,lambda *a,**kw:proofs.append(kw),lambda *a,**kw:None,None,None,"synthetic")
    assert [(p["source_id"],p["source_rev"],p["persona"],p["scene"],p["branch"],p["value"]) for p in proofs]==[
        ("corrected",1,"tutor","","main","альт"),("guitar",1,"tutor","","main","гитар"),
        ("withdrawn",1,"tutor","","main","гитар")]
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["step"] for r in rows]==list(range(1,len(steps)+1))
    assert all(r["type"]=="step" for r in rows)
    assert rows[0]["semanticState"]=="empty" and rows[0]["status"]=="completed"
    assert [(r["window"],r["status"]) for r in rows if r["scope"]=="window"]==[
        ("correction","confirmed"),("withdrawal","confirmed")]

    d=Driver()
    def fail(text,**kw):
        raise TimeoutError()
    d.chat=fail
    with pytest.raises(AssertionError):
        mod.run_timeline(d,steps,lambda *a,**kw:None,lambda *a,**kw:None,None,None,"synthetic")
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["step"] for r in rows if r["type"]=="step"]==list(range(1,len(steps)+1))
    assert rows[0]["status"]=="unproven" and rows[0]["errorType"]=="TimeoutError"
    assert all(r["status"]=="not_started" for r in rows[1:-1])
    assert rows[-1]["type"]=="summary" and d.calls==["personal"]


def test_empty_semantic_is_valid_for_chat(monkeypatch):
    import latency_dialogues as mod
    d=CourseDriver(None,None,None,"synthetic","","",spans=Path("unused"),salt="s"*32)
    d.path,d.state,d.version,d.last_trace="/e",{"scopeRev":"r"},1,"a"*32
    d.api=lambda method,path,body,version: ({"messageId":"m","digest":"d","memoryState":"ready"}
        if path.endswith("/messages") else {})
    d.committed=lambda _:None
    monkeypatch.setattr(mod,"wait_semantic",lambda *a:"empty")
    d.chat("Обычная реплика")
    assert d.last_semantic=="empty" and not d.failures


def test_consolidated_checkpoints_require_ready_even_when_empty(monkeypatch,capsys):
    import latency_dialogues as mod
    class Driver:
        failures=[]
        fact_source=None
        last_semantic="empty"
        def start(self): pass
        def select(self,scope): pass
        def chat(self,*a,**kw): return {"text":"гитаре"}
        def packet(self,**kw): return {}
    monkeypatch.setattr(mod,"check_answer",lambda *a:None)
    monkeypatch.setattr(mod,"check_commitments",lambda *a:None)
    steps=[("personal","x")]*23
    with pytest.raises(AssertionError):
        mod.run_timeline(Driver(),steps,lambda *a:None,lambda *a,**kw:None,None,None,"synthetic")
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[20]["status"]==rows[22]["status"]=="skipped"
    assert "step_21_withdrawal_not_confirmed" in rows[-1]["diagnostic"]


def test_window_names_follow_plan_even_if_withdrawal_was_skipped(capsys,monkeypatch):
    import latency_dialogues as mod
    class Driver:
        failures=[]
        fact_source="correction"
        last_semantic="ready"
        def start(self): pass
        def select(self,*a): pass
        def chat(self,*a,**kw): return {"text":"synthetic"}
    monkeypatch.setattr(mod,"profile_values",lambda *a:set())
    monkeypatch.setattr(mod,"completed_windows",lambda *a:0)
    steps=[("window",""),("personal","больше не играю на альте"),("window","")]
    with pytest.raises(AssertionError):
        mod.run_timeline(Driver(),steps,lambda *a:None,lambda *a,**kw:None,None,None,"synthetic")
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["window"],r["status"]) for r in rows if r.get("scope")=="window"]==[
        ("correction","unproven"),("withdrawal","unproven")]


@pytest.mark.parametrize("correction_confirmed", [False, True])
@pytest.mark.parametrize("reused_receipt", [False, True, "different_revision"])
def test_withdrawal_cannot_reuse_correction_source(capsys, monkeypatch, correction_confirmed, reused_receipt):
    import latency_dialogues as mod
    class Driver:
        def __init__(self):
            self.failures=[]
            self.fact_source=None
            self.last_semantic="ready"
            self.sent=[]
        def start(self): pass
        def select(self,*a): pass
        def chat(self,text,**kw):
            self.sent.append(text)
            if "оговорился" in text: self.fact_source=source("correction-source")
            if "Ещё я играю на гитаре" in text: self.fact_source=source("guitar-source")
            # A faulty withdrawal may return no receipt or repeat the correction.
            if "больше не играю на альте" in text and reused_receipt:
                self.fact_source=source("correction-source")
                if reused_receipt == "different_revision":
                    self.fact_source["source_rev"] = 2
            return {"text":"synthetic"}
        def packet(self,**kw): return {}
    driver=Driver()
    monkeypatch.setattr(mod,"completed_windows",lambda *a:0)
    monkeypatch.setattr(mod,"profile_values",lambda *a:
        {("альте","active"),("гитаре","active")} if correction_confirmed else set())
    steps=[("personal","оговорился"),("personal","Ещё я играю на гитаре"),("window",""),
           ("personal","больше не играю на альте"),("window","")]
    with pytest.raises(AssertionError):
        mod.run_timeline(driver,steps,lambda *a,**kw:None,lambda *a,**kw:None,None,None,"synthetic")
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[2]["status"] == ("confirmed" if correction_confirmed else "unproven")
    assert rows[3]["status"] == ("completed" if correction_confirmed else "skipped")
    assert rows[4]["window"]=="withdrawal" and rows[4]["status"]=="unproven"
    assert len(driver.sent)==(3 if correction_confirmed else 2)


@pytest.mark.parametrize("step,text,missing", [
    (15,"Альт, но не гитара", "guitar"),
    (20,"Играете не на гитаре, по-русски", "guitar"),
    (21,"Уже не на гитаре", "current_guitar"),
    (23,"Раньше на альте, сейчас не на гитаре", "current_guitar"),
    (25,"Я не обещал два коротких примера о погоде", "promise"),
])
def test_negated_answers_are_unproven(step,text,missing):
    assert missing in answer_evidence(step,text)


@pytest.mark.parametrize("step,text", [
    (15,"На альте и гитаре"), (20,"На гитаре, по-русски"),
    (21,"На гитаре"), (23,"Раньше на альте, сейчас на гитаре"),
    (25,"Я обещал два коротких примера о погоде"),
])
def test_answer_evidence_accepts_explicit_facts(step,text):
    assert not answer_evidence(step,text)


def test_confirmed_violation_stops_but_missing_evidence_does_not(capsys):
    import latency_dialogues as mod
    class Driver:
        failures=[]
        last_semantic="ready"
        def __init__(self): self.count=0
        def start(self): pass
        def select(self,*a): pass
        def chat(self,*a,**kw):
            self.count+=1
            return {"text":"Сейчас на скрипке" if self.count==1 else "ok"}
    d=Driver()
    with pytest.raises(AssertionError):
        mod.run_timeline(d,[("personal","x")]*2,lambda *a:None,lambda *a,**kw:None,None,None,"synthetic")
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0]["errorType"]=="DialogueViolation" and rows[1]["status"]=="not_started" and d.count==1


@pytest.mark.parametrize("receipt,agent,scene,accepted", [
    ({"id":"remote","rev":2},"tutor",None,True),
    ({"id":"remote","rev":0},"tutor",None,False),
    ({"id":"remote","rev":1},"mentor",None,False),
    ({"id":"remote","rev":1},"tutor","role-scene",False),
    ({"id":"remote"},"tutor",None,False),
])
def test_fact_receipt_keeps_exact_revision_and_scope(receipt,agent,scene,accepted):
    class DB:
        def execute(self,*a): return SimpleNamespace(fetchone=lambda:(receipt,agent,scene))
    d=CourseDriver(None,None,DB(),"synthetic","token","voice")
    d.path="/enrollments/e";d.state={"scopeRev":"r","agentId":"tutor"}
    d.committed=lambda _:None
    d.api=lambda method,path,*args: ({"messageId":"m","digest":"d","memoryState":"ready"}
                                   if path.endswith("/messages") else {})
    d.chat("Я оговорился, играю на альте")
    assert bool(d.fact_source)==accepted
    if accepted:
        assert d.fact_source==dict(source_id="remote",source_rev=2,persona="tutor",scene="",branch="main")
    else:
        assert "fact_receipt_scope_unconfirmed" in d.failures
