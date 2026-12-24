"""Disposable local Memory + User Profile test. Synthetic data only."""

import hashlib
import json
import os
import socket
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import psycopg
import requests
import uvicorn
from dialog import root

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.user_profile.register_projection import register_projection

port = int(os.environ["TEST_PG_PORT"])
md = f"postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory"
pd = f"postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile"
app = "persea-" + uuid.uuid4().hex[:10]
token = uuid.uuid4().hex
cred = {
    "sha256": hashlib.sha256(token.encode()).hexdigest(),
    "principal": "backend",
    "tenants": ["studio"],
}
users = ["student", "control"]
scenes = ["", "cafe", "hotel"]


def grant(u, scene):
    return dict(
        app_id=app,
        tenant="studio",
        principal="backend",
        user=u,
        persona="tutor",
        relation="pair-" + u,
        channel="web",
        audience="private",
        **({"scene": scene} if scene else {}),
    )


with psycopg.connect(md) as db:
    migrate(db, "memory")
    register(
        db,
        {
            "app_id": app,
            "config_revision": 1,
            "tenants": ["studio"],
            "config": {
                "memory_mode": "standard",
                "profile_integration": True,
                "profile_evidence": {"enabled": True},
            },
            "credential": cred
            | {
                "permissions": [
                    "session.open",
                    "event.write",
                    "memory.context",
                    "context.read",
                    "memory.write_explicit",
                    "owner.manage",
                    "profile.evidence",
                    "memory.search",
                ]
            },
        },
    )
    for u in users:
        for sc in scenes:
            register_contact(
                db,
                grant(u, sc)
                | {
                    "speakers": [
                        {"role": r, "id": i}
                        for r, i in [("user", u), ("agent", "tutor")]
                    ]
                },
            )
with psycopg.connect(pd) as db:
    migrate(db, "user-profile")
    register(
        db,
        {
            "app_id": app,
            "config_revision": 1,
            "tenants": ["studio"],
            "config": {},
            "credential": cred
            | {
                "permissions": [
                    "profile.write",
                    "profile.manage",
                    "profile.project",
                    "memory.invalidate",
                    "profile.delegate",
                ]
            },
        },
    )
    for u in users:
        register_subject(
            db, {"app_id": app, "tenant": "studio", "principal": "backend", "user": u}
        )
        for sc in scenes:
            register_projection(
                db,
                grant(u, sc)
                | {"scene": sc or None, "branch": "main", "allow_initiative": False},
            )
servers = []
tmp = tempfile.TemporaryDirectory()
routes = Path(tmp.name) / "routes.json"
routes.write_text(json.dumps({app: {"studio": token}}))
os.environ.update(
    MEMORY_PROFILE_ROUTES_FILE=str(routes), PROFILE_MEMORY_ROUTES_FILE=str(routes)
)
for name, dsn, key in [
    ("memory", md, "MEMORY_API_URL"),
    ("user-profile", pd, "USER_PROFILE_API_URL"),
]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(10)
    os.environ[key] = "http://127.0.0.1:" + str(s.getsockname()[1])
    with patch.dict(os.environ, {"COMPANION_SERVICE": name, "DATABASE_URL": dsn}):
        server = uvicorn.Server(uvicorn.Config(create_app(), log_level="error"))
    servers.append(server)
    threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True).start()
    for _ in range(150):
        if server.started:
            break
        time.sleep(0.02)
    assert server.started
http = requests.Session()
http.trust_env = False


def post(path, body, key=None, expected=200):
    headers = {"Authorization": "Bearer " + token}
    if key:
        headers["Idempotency-Key"] = key
    r = http.post(
        os.environ["MEMORY_API_URL"] + "/v1/sessions" + path,
        headers=headers,
        json=body,
        timeout=30,
    )
    assert r.status_code == expected, (path, r.status_code, r.text[:400])
    return r.json()


def session(sc="", u="student", suffix="one"):
    sel = {"user": u, "persona": "tutor", "channel": "web", "audience": "private"}
    if sc:
        sel.update(scene=sc)
    key = "chat-" + u + "-" + (sc or "general") + "-" + suffix
    return post("", {"client_session": key, "select": sel}, key)


def call(s, route, body, key=None, expected=200):
    return post("/" + s["session_id"] + "/" + route, body, key, expected)


def event(s, turn, role, data):
    k = "e" + uuid.uuid4().hex
    meta = {
        "event_id": k,
        "turn_id": turn,
        "source_id": k,
        "source_rev": 1,
        "role": role,
        "speaker": "student" if role == "user" else "tutor",
        "origin": "conversation",
        "at": datetime.now(UTC).isoformat(),
        "modality": "text",
    }
    body = {
        "write_ref": s["write_ref"],
        "policy_epoch": s["stamp"]["policy_epoch"],
        "branch_rev": s["stamp"]["branch_rev"],
        "event": {"meta": meta, "data": data},
    }
    receipt = call(s, "events", body, k)
    return receipt["source"]


def save(s, ref, area, field, value, kind="stated_fact", expected=200):
    body = {
        "op": "remember",
        "area": area,
        "write_ref": s["write_ref"],
        "fact": {"field": field, "kind": kind, "value": value},
        "basis": {"refs": [ref]},
    }
    k = "save" + uuid.uuid4().hex
    result = call(s, "commands", body, k, expected)
    if expected == 200:
        assert result == call(s, "commands", body, k)
    return result


def context(s, q):
    return call(
        s,
        "context",
        {
            "purpose": "direct_answer",
            "query": q,
            "budget": {"tokens": 1024, "encoding": "o200k_base"},
        },
    )


agents = []


def pair(s, t, user, reply=None):
    ref = event(s, t, "user", {"kind": "message", "stage": "final_input", "text": user})
    if reply:
        target = event(
            s, t, "agent", {"kind": "message", "stage": "generated", "text": reply}
        )
        agents.append(target)
        event(
            s,
            t,
            "agent",
            {
                "kind": "delivery",
                "target": target,
                "confirmed": "shown",
                "prefix_chars": len(reply),
            },
        )
    event(s, t, "agent", {"kind": "turn_end"})
    return ref


base = session()
r = pair(base, "general1", "Запомни для наших уроков мой формат объяснений — Маяк-42.")
save(base, r, "relation", "format", "Маяк-42")
r = pair(base, "general2", "Запомни в моём профиле, я играю на альте.")
save(base, r, "profile", "music.instrument", "альт")
print("base", context(base, "format music.instrument")["rendered"])

for sc, code, person in [
    ("cafe", "LIME-728", "pilot Nora"),
    ("hotel", "CORAL-391", "chef Ben"),
]:
    s = session(sc)
    rows = [json.loads(l) for l in (root / (sc + ".jsonl")).read_text().splitlines()]
    ms = http.get(
        "http://127.0.0.1:18081/api/sessions/" + rows[0]["session"], timeout=15
    ).json()["messages"]
    assert [m["content"] for m in ms if m["role"] == "user"] == [
        row["user"] for row in rows
    ]
    assert len(ms) == len(rows) * 2 and code in rows[-1]["reply"]
    for n, row in enumerate(rows):
        ref = pair(s, row["turn"], row["user"], row["reply"])
        if n == 0:
            assert code in row["user"] and person in row["user"].replace("called ", "")
            save(s, ref, "scene", "reservation", person + " " + code, "fiction")
            save(s, ref, "profile", "human.name", person.split()[-1], expected=403)
            save(s, ref, "relation", "reservation", code, "fiction", 403)
    assert session(sc)["session_id"] == s["session_id"]
    print(sc, len(rows))
for u in users:
    for sc in scenes:
        fresh = session(sc, u, "fresh")
        packets = [context(fresh, q) for q in ("reservation", "format", "Nora", "Ben")]
        text = " ".join(p["rendered"] for p in packets)
        for mark, visible in [
            ("LIME-728", sc == "cafe"),
            ("CORAL-391", sc == "hotel"),
            ("альт", True),
            ("Маяк-42", True),
        ]:
            assert (mark in text) == (visible and u == "student")
        print("isolation ok", u, sc, packets[0]["coverage"])
        (root / (u + sc + ".json")).write_text(json.dumps(packets, ensure_ascii=False))

row = json.loads((root / "intro.jsonl").read_text())
name = json.loads((root / "extractname.jsonl").read_text())["reply"].strip()
assert name.isalpha() and row["user"].startswith("Меня зовут " + name + ".")
ref = pair(base, row["turn"], row["user"], row["reply"])
save(base, agents[-1], "profile", "human.name", name, expected=403)
save(base, ref, "profile", "human.name", name)
for sc in scenes:
    packet = context(session(sc, suffix="newname"), "human.name")
    assert name in packet["rendered"]
    assert all(
        v not in packet["rendered"] for v in ("Nora", "Ben", "LIME-728", "CORAL-391")
    )
    assert (
        name not in context(session(sc, "control", "newname"), "human.name")["rendered"]
    )
with psycopg.connect(pd) as db:
    assert db.execute(
        "SELECT user_id,count(*) FROM user_profile_claims WHERE app_id=%s GROUP BY user_id",
        (app,),
    ).fetchall() == [("student", 2)]
with psycopg.connect(md) as db:
    records = db.execute(
        "SELECT area,scene_key,count(*) FROM memory_records WHERE app_id=%s GROUP BY area,scene_key",
        (app,),
    ).fetchall()
    assert set(records) == {
        ("relation", "", 1),
        ("scene", "cafe", 1),
        ("scene", "hotel", 1),
    }
    events = db.execute(
        """SELECT scene_key,event->'meta'->>'role',event->'meta'->>'speaker',count(*)
        FROM memory_event_revisions WHERE app_id=%s AND event->'data'->>'kind'='message'
        GROUP BY 1,2,3""",
        (app,),
    ).fetchall()
    for sc, count in [("cafe", 21), ("hotel", 13)]:
        assert (sc, "user", "student", count) in events and (
            sc,
            "agent",
            "tutor",
            count,
        ) in events
    print(records, events)
for server in servers:
    server.should_exit = True
print("PASS", app)
