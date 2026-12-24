"""Exercise delivery evidence and corrections independently of model variability."""

import hashlib
import os
import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import Mock, patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.memory.agent_actions import candidates, select_actions, store_actions
from services.memory.engine_queue import register_outbox
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.memory.register_contact import register_contact
from services.memory.window_supersession import supported


class DecisionTest(unittest.TestCase):
    def test_lost_ack_replays_exact_owner_command(self):
        from services.memory import window_supersession as worker

        db = Mock()
        db.transaction.return_value = nullcontext()
        snapshot = {"window": "w", "scope": ("app", "tenant", "student", "agent")}
        peer = {"window": "new", "sources": [{"id": "s", "revision": 1}]}
        db.execute.return_value.fetchall.return_value = [
            ("old", 1, 7, "key", "new", worker._evidence_hash(snapshot, peer))
        ]
        ack = {
            "claim_id": "old",
            "revision": 2,
            "profile_version": 8,
            "state": "rejected",
        }
        with (
            patch.object(worker, "_guard"),
            patch.object(worker, "capture", return_value=peer) as capture,
            patch.object(worker, "submit", side_effect=[TimeoutError(), ack]) as send,
        ):
            with self.assertRaises(TimeoutError):
                worker._deliver_pending(db, snapshot, "first")
            self.assertEqual(db.execute.call_count, 1)
            capture.return_value = dict(peer, sources=[])
            with self.assertRaises(worker.ContactNotAuthorized):
                worker._deliver_pending(db, snapshot, "revoked")
            self.assertEqual(send.call_count, 1)
            capture.return_value = peer
            worker._deliver_pending(db, snapshot, "next")
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])
            self.assertEqual(send.call_args.args[-2:], ("key", "old"))
            self.assertIn("completed=true", db.execute.call_args.args[0])

    def test_only_one_unedited_disputed_pair_in_source_order(self):
        from services.memory import window_supersession as worker

        db = Mock()
        records = [
            ("a", "goal", "s1", "w1", 10, "session1", 1),
            ("b", "goal", "s2", "w2", 20, "session2", 1),
        ]
        db.execute.return_value.fetchall.return_value = records
        snapshot = {
            "scope": ("app", "tenant", "u", "p"),
            "window": "w2",
            "sources": [{"id": "s2", "text": "I changed to business"}],
        }
        prior = {"sources": [{"id": "s1", "text": "I study for travel"}]}
        old = {
            "claim_id": "a",
            "state": "disputed",
            "basis_type": "memory",
            "qualifier": {},
            "revision": 1,
            "fact": {"field": "goal", "value": "travel"},
        }
        new = old | {"claim_id": "b", "fact": {"field": "goal", "value": "business"}}
        with (
            patch.object(worker, "capture", return_value=prior),
            patch.object(worker, "owner_pages") as pages,
        ):

            def pairs(*items):
                pages.return_value = [(2, items)]
                return list(worker._pairs(db, snapshot, ["goal"]))

            self.assertEqual(pairs(old, new)[0][2:4], ("a", "b"))
            for change in (
                {"revision": 2},
                {"state": "active"},
                {"basis_type": "form"},
                {"qualifier": {"scene": "role"}},
                {"fact": {"field": "goal", "value": "absent"}},
            ):
                self.assertFalse(pairs(old | change, new))
            self.assertFalse(pairs(old, new, old | {"claim_id": "c"}))
            records.reverse()
            self.assertFalse(pairs(old, new))

    def test_strict_citations(self):
        lines = ["I was wrong about my instrument.", "I play viola."]
        result = {"superseded": True, "withdrawal": lines[0], "replacement": lines[1]}
        self.assertTrue(supported(result, lines, lines[1]))
        for change in (
            {"superseded": 1},
            {"superseded": False},
            {"withdrawal": lines[1]},
            {"withdrawal": "I made that up"},
            {"replacement": "Not mentioned"},
        ):
            self.assertFalse(supported(result | change, lines, lines[1]))

    def test_only_source_indices(self):
        row = ("answer", 1, "receipt", 1, "do not store this")
        raw = [{"index": i, "kind": "commitment"} for i in (-1, True, 1, 0, 0)]
        self.assertEqual(
            select_actions([row], {"actions": raw}), [(*row[:4], "commitment")]
        )
        self.assertFalse(
            select_actions([row], {"actions": [{"index": 0, "kind": "completed"}]})
        )

    def test_no_automatic_change_by_default(self):
        from services.memory.window_supersession import reconcile_window

        db = Mock()
        db.execute.return_value.fetchone.return_value = ({},)
        engine = Mock()
        reconcile_window(db, {"scope": ("app", "t", "u", "p")}, None, engine)
        engine.window_decision.assert_not_called()


@unittest.skipUnless(os.environ.get("TEST_PG_PORT"), "requires disposable PostgreSQL")
class DeliveryTest(unittest.TestCase):
    def test_partial_duplicate_and_revocation(self):
        app = "action-" + uuid4().hex
        port = int(os.environ["TEST_PG_PORT"])
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, "memory")
            register(
                db,
                {
                    "app_id": app,
                    "config_revision": 1,
                    "config": {"memory_mode": "standard", "agent_actions": True},
                    "tenants": ["studio"],
                    "credential": {
                        "sha256": hashlib.sha256(app.encode()).hexdigest(),
                        "principal": "backend",
                        "permissions": [
                            "session.open",
                            "owner.manage",
                            "event.write",
                            "memory.context",
                            "context.read",
                        ],
                        "tenants": ["studio"],
                    },
                },
            )
            for scene in ("hotel", "cafe"):
                register_contact(
                    db,
                    {
                        "app_id": app,
                        "tenant": "studio",
                        "principal": "backend",
                        "user": "u",
                        "persona": "p",
                        "relation": "r",
                        "channel": "web",
                        "audience": "private",
                        "scene": scene,
                        "speakers": [
                            {"role": "user", "id": "u"},
                            {"role": "agent", "id": "p"},
                        ],
                    },
                )
        with patch.dict(
            os.environ, {"COMPANION_SERVICE": "memory", "DATABASE_URL": dsn}
        ):
            client = TestClient(create_app())

        def post(path, body):
            response = client.post(
                "/v1/sessions" + path,
                json=body,
                headers={
                    "Authorization": "Bearer " + app,
                    "Idempotency-Key": uuid4().hex,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def open_chat(scene):
            return post(
                "",
                {
                    "client_session": uuid4().hex,
                    "select": {
                        "user": "u",
                        "persona": "p",
                        "channel": "web",
                        "audience": "private",
                        "scene": scene,
                    },
                },
            )

        s = open_chat("hotel")

        def event(key, turn, role, data):
            return post(
                "/" + s["session_id"] + "/events",
                {
                    "write_ref": s["write_ref"],
                    "policy_epoch": s["stamp"]["policy_epoch"],
                    "branch_rev": s["stamp"]["branch_rev"],
                    "event": {
                        "meta": {
                            "event_id": key,
                            "turn_id": turn,
                            "source_id": key,
                            "source_rev": 1,
                            "speaker": "u" if role == "user" else "p",
                            "role": role,
                            "origin": "conversation",
                            "at": datetime.now(UTC).isoformat(),
                            "modality": "text",
                        },
                        "data": data,
                    },
                },
            )["source"]

        for t, n in [("first", 2), ("second", 9)]:
            event(
                "u" + t,
                t,
                "user",
                {"kind": "message", "stage": "final_input", "text": "When?"},
            )
            ref = event(
                "a" + t,
                t,
                "agent",
                {"kind": "message", "stage": "generated", "text": "At 08:00."},
            )
            event(
                "d" + t,
                t,
                "agent",
                {
                    "kind": "delivery",
                    "confirmed": "shown",
                    "target": ref,
                    "prefix_chars": n,
                },
            )
            event("end" + t, t, "agent", {"kind": "turn_end"})
        with psycopg.connect(dsn, autocommit=True) as db:
            while register_outbox(db):
                pass
            db.execute(
                "UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s AND source_id IN (SELECT service_id FROM memory_event_sources WHERE app_id=%s AND source_id IN ('ufirst','usecond'))",
                (app, app),
            )
            pin_published(db)
            bank = db.execute(
                "SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s AND status='published'",
                (app,),
            ).fetchone()[0]
            with db.transaction():
                w = capture_window(db, (app, "studio", "u", "p"), bank)
                enqueue_window(db, w)
                db.execute(
                    "UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                    (w,),
                )
                rows = candidates(db, w)
                self.assertEqual(len(rows), 1)
                selected = select_actions(
                    rows, {"actions": [{"index": 0, "kind": "information"}]}
                )
                for _ in range(2):
                    store_actions(db, w, (rows, selected))
                self.assertEqual(
                    db.execute(
                        "select count(*) from memory_agent_actions where window_id=%s",
                        (w,),
                    ).fetchone()[0],
                    1,
                )

        def context(scene):
            return post(
                "/" + open_chat(scene)["session_id"] + "/context",
                {
                    "purpose": "direct_answer",
                    "query": "breakfast",
                    "budget": {"tokens": 2048, "encoding": "o200k_base"},
                },
            )["rendered"]

        self.assertIn("08:00", context("hotel"))
        self.assertNotIn("08:00", context("cafe"))
        post("/" + s["session_id"] + "/event-revocations", {"source_ids": ["dsecond"]})
        self.assertNotIn("08:00", context("hotel"))
