"""Probe the Courses PostgreSQL budget through the real local model gateway.

Run with Docker and local Ollama available:
PYTHONPATH=. .venv/bin/python -B scripts/learning_lab/mastery_budget_probe.py
The Library and PostgreSQL are disposable lab instances. No demo database is used.
"""

import json
import os
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses import local_model
from services.courses.engine.deeptutor.mastery_gateway import mastery_gateway
from services.courses.learning import mastery_guard
from services.courses.storage import connect, uid
from services.courses.tests import test_mastery_authoring

library_lab = test_mastery_authoring.library_lab

LIMIT = 10_000


def test_live_shared_budget(library_lab):
    os.environ["COURSES_DEEPTUTOR_EDITIONS"] = library_lab
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    assert login.status_code == 200, login.text
    client.headers["x-csrf-token"] = login.json()["csrf"]
    manifest = programs.mastery_programs()["physics-intro"]
    response = client.post("/v2/courses/enrollments", json={
        "editionId": library_lab, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    }, headers={"if-match": '"0"', "idempotency-key": uid()})
    assert response.status_code == 200, response.text
    enrollment = response.json()["resourceId"]
    root, lease = uid(), uid()
    with connect() as db:
        binding = db.execute("SELECT id FROM learning_mastery_bindings WHERE enrollment=%s",
                             (enrollment,)).fetchone()[0]
        command = db.execute("SELECT id FROM learning_mastery_commands WHERE binding=%s",
                             (binding,)).fetchone()[0]
        # Prepare a sent command in this disposable fixture, without running a native worker.
        db.execute("INSERT INTO learning_mastery_turns(id,binding,token_limit) VALUES(%s,%s,%s)",
                   (root, binding, LIMIT))
        db.execute("""UPDATE learning_mastery_commands SET kind='turn', root_turn=%s,
                   status='sent', lease=%s, expires=now()+interval '10 minutes' WHERE id=%s""",
                   (root, lease, command))
    guard = mastery_guard.for_binding(binding, command, lease)
    reservations = []
    reserve = guard.reserve

    def observe_reservation(ident, request, amount):
        accepted = reserve(ident, request, amount)
        reservations.append((amount, accepted))
        return accepted

    guard = replace(guard, reserve=observe_reservation)
    forwarded = []
    upstream = local_model.URL

    class Counter(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            forwarded.append(True)
            with httpx.Client(trust_env=False, timeout=180, follow_redirects=False) as http:
                reply = http.post(upstream, content=body, headers={"Content-Type": "application/json"})
            self.send_response(reply.status_code)
            self.send_header("Content-Type", reply.headers.get("content-type", "application/json"))
            self.end_headers()
            self.wfile.write(reply.content)

    with ThreadingHTTPServer(("127.0.0.1", 0), Counter) as proxy:
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        local_model.URL = f"http://127.0.0.1:{proxy.server_port}/chat"
        try:
            with mastery_gateway() as (profile, server, _):
                server.lesson_guard, server.lesson_binding = guard, binding
                server.lesson_operation, server.lesson_mode = command, "study"
                headers = {"Authorization": "Bearer " + profile["api_key"]}
                with httpx.Client(trust_env=False, timeout=200) as http:
                    def call(content):
                        return http.post(profile["base_url"] + "/chat/completions", headers=headers,
                            json={"model": local_model.MODEL, "max_tokens": 32,
                                  "messages": [{"role": "user", "content": content}]})

                    first = call("Объясни скорость.")
                    first.raise_for_status()
                    assert len(reservations) == 1 and reservations[0][1]
                    first_amount = reservations[0][0]
                    assert first_amount < LIMIT
                    # Equal byte length for the changed prefix, then ASCII padding.
                    # The nested request fits the full budget exactly.
                    nested = "Объясни скорость." + "x" * (LIMIT - first_amount)
                    second = call(nested)
                    repeated = call(nested)
                    assert second.status_code == repeated.status_code == 403
        finally:
            local_model.URL = upstream
            proxy.shutdown()
    with connect() as db:
        spend = db.execute("""SELECT reserved,used FROM learning_mastery_spend
                            WHERE binding=%s AND root_turn=%s""", (binding, root)).fetchall()
    assert len(spend) == len(forwarded) == 1
    assert 0 < spend[0][1] <= spend[0][0] <= LIMIT
    assert reservations[1:] == [(LIMIT, False), (LIMIT, False)], reservations
    assert spend[0][1] + reservations[1][0] > LIMIT
    print(json.dumps({"first": first.status_code, "nested": second.status_code,
                      "repeat": repeated.status_code, "limit": LIMIT,
                      "spend": spend, "reservations": reservations,
                      "upstream_calls": len(forwarded)}, indent=2))


if __name__ == "__main__":
    os.environ["LEARNING_LAB_TEST"] = "1"
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
