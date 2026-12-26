"""Private AT-06 real Voice socket / in-process Courses and Memory bridge."""
import json
import os

import pytest

if os.getenv("ROLLBACK_STUDY_ISOLATED") != "1":
    pytest.skip("requires private rollback-study runner", allow_module_level=True)

from pathlib import Path
import socketserver
import subprocess
import threading
import time

from services.courses.tests.test_live_rollback import (
    isolated as isolated, Bridge, mode, enroll_memory, subject_for, snapshot, FLAGS)
from services.courses.tests.test_course_message_races import prepare
from services.courses.interaction import dispatch, messages
from services.courses import lesson, worker
from services.courses.storage import connect


def test_voice_same_profile_rollback(isolated, monkeypatch):
    mp = isolated
    root = Path(os.environ["ROLLBACK_STUDY_ROOT"])
    bridge_path = root / "b"
    mp.setenv("COURSES_VOICE_SECRET", "synthetic-voice-rollback-secret")
    mp.setenv("COURSES_ENGINE", "reference")
    mp.setenv("COURSES_ROUTES", "reference")
    mp.setattr(dispatch, "Companion", Bridge)
    mp.setattr(messages, "_style", lambda *args: None)
    mp.setattr(messages, "generate", lambda *a, **kw: ("Synthetic reply.", None))
    c, path, token, _, _ = prepare(mp, True)
    subject = subject_for(token)
    enroll_memory(subject)

    def flags(name):
        assert name in ("A", "D")
        for flag in FLAGS:
            mp.setenv(flag, "1" if name == "D" else "0")

    def ticket():
        deadline = time.monotonic() + 4
        while True:
            with connect() as db:
                busy = db.execute("""SELECT count(*) FROM call_grants
                    WHERE subject_id=%s AND NOT revoked AND expires_at>now()""", (subject,)).fetchone()[0]
            if not busy:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Voice close not acknowledged")
            time.sleep(.02)
        view = c.get(path)
        if view["current"] is None:
            assert "next" in view["allowedActions"], (view["state"], view["allowedActions"])
            c.post(path + "/actions", {"action":"next"}, view["version"])
            while worker.tick(lesson.apply): pass
            view = c.get(path)
        card = view["current"]
        assert card is not None
        if not card["shown"]:
            c.post(path + "/deliveries/" + card["deliveryId"] + "/ack",
                   {"attemptId":card["attemptId"],"digest":card["digest"],"status":"shown"},
                   view["version"])
        l = c.get(path + "/lesson")
        body = {k:l[k] for k in ("generation","modeRev","scopeRev","lessonId")}
        body["protocol"] = "course.v2"
        endpoint = "live-call-preparations" if os.environ.get("COURSES_LIVE_PREPARE") == "1" else "live-calls"
        grant = c.post(path + "/lesson/" + endpoint, body, c.get(path)["version"])
        card = c.get(path)["current"]
        return dict(callId=grant["callId"], ticket=grant["ticket"],
                    deliveryId=card["deliveryId"], contentRev=card["digest"], endpoint=endpoint)

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
        allow_reuse_address = False
    mutex = threading.Lock()

    with mode(mp, "D", c):
        flags("D")
        # Task/role mode is used for the assessed answer. Keep this scope across
        # the same voice connection and all feature switches.
        view = c.get(path)
        if view["current"] is None:
            assert "next" in view["allowedActions"], (view["state"], view["allowedActions"])
            c.post(path + "/actions", {"action":"next"}, view["version"])
            while worker.tick(lesson.apply): pass
        view = c.get(path)
        assert view["current"] is not None, (view["state"], view["allowedActions"])
        view = c.get(path)
        card = view["current"]
        if not card["shown"]:
            c.post(path + "/deliveries/" + card["deliveryId"] + "/ack",
                   {"attemptId":card["attemptId"],"digest":card["digest"],"status":"shown"},
                   view["version"])
        l = c.get(path + "/lesson")
        c.post(path + "/lesson/settings", {"scope":"role", "conversation":False,
                                           "scopeRev":l["scopeRev"]}, c.get(path)["version"])
        l = c.get(path + "/lesson")
        response = c.c.put("/v1/courses" + path + "/lesson/mode", json={"mode":"auto"},
                           headers={"if-match":f'"{l["modeRev"]}"',"idempotency-key":__import__("uuid").uuid4().hex})
        assert response.status_code == 200, response.text
        initial = snapshot(subject)
        def verdicts():
            with connect() as db:
                return db.execute("SELECT count(*) FROM verdicts WHERE subject_id=%s", (subject,)).fetchone()[0]
        initial_verdicts = verdicts()
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                raw = self.rfile.readline(65537)
                if not raw or len(raw)>65536: return
                try:
                    request = json.loads(raw)
                    with mutex:
                        if "control" in request:
                            cmd = request["control"]
                            if cmd in ("D", "A"):
                                flags(cmd)
                                result = {}
                            elif cmd == "ticket":
                                result = ticket()
                            elif cmd == "tick":
                                while worker.tick(lesson.apply): pass
                                result = {}
                            elif cmd == "snapshot":
                                state = snapshot(subject)
                                result = dict(operations=state[1], messages=state[2],
                                              generation=state[5], events=state[4], verdicts=verdicts())
                            else:
                                raise ValueError("Unknown control")
                        else:
                            event = request["event"]
                            assert event["type"].startswith("course.v2.")
                            r = c.c.post("/internal/course-v2/turn-events", json=event,
                                headers={"authorization":"Bearer synthetic-voice-rollback-secret"})
                            if r.status_code != 200:
                                raise ValueError("Ingress " + str(r.status_code))
                            result = r.json()
                    out = {"ok":True,"body":result}
                except Exception as e:
                    out = {"ok":False,"error":type(e).__name__}
                self.wfile.write(json.dumps(out).encode()+b"\n")
        bridge_path.unlink(missing_ok=True)
        server = Server(str(bridge_path), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            env["ROLLBACK_VOICE_SOCKET"] = str(bridge_path)
            env["ROLLBACK_STUDY_REPO"] = str(Path(__file__).resolve().parents[3])
            env["ROLLBACK_STUDY_ROOT"] = str(root)
            env["ROLLBACK_STUDY_ISOLATED"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            subprocess.run(["node","--import","tsx",str(Path(__file__).with_name("live_rollback_voice.mts"))],env=env,
                           cwd=env["ROLLBACK_STUDY_REPO"],check=True,timeout=45)
        finally:
            server.shutdown()
            server.server_close()
            bridge_path.unlink(missing_ok=True)
            thread.join(timeout=5)
        final = snapshot(subject)
        assert final[5] == initial[5]
        assert verdicts() == initial_verdicts + 1
