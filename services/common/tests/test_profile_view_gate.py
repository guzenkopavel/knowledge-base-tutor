"""One request, one owner gate. No lock or admission may cross requests."""

import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from services.common import python_app
from services.common.migrate import migrate
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.memory_evidence_client import Evidence
from services.user_profile.register_projection import register_projection
from services.user_profile.request_gate import try_exclusive

PORT = os.getenv("TEST_PG_PORT")


@unittest.skipUnless(PORT, "requires disposable PostgreSQL")
class ProfileViewGate(unittest.TestCase):
    def setUp(self):
        self.dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile"
        self.app = "gate-" + uuid4().hex
        self.scope = {
            "user": "u",
            "tenant": "test",
            "persona": "tutor",
            "relation": "pair",
            "channel": "web",
            "audience": "private",
            "scene": None,
            "branch": "main",
        }
        owner = {"app_id": self.app, "principal": "test"}
        with psycopg.connect(self.dsn) as db:
            migrate(db, "user-profile")
            register(
                db,
                {
                    "app_id": self.app,
                    "config_revision": 1,
                    "config": {},
                    "tenants": ["test"],
                    "credential": {
                        "sha256": hashlib.sha256(self.app.encode()).hexdigest(),
                        "principal": "test",
                        "permissions": ["profile.project"],
                        "tenants": ["test"],
                    },
                },
            )
            register_subject(db, dict(owner, user="u", tenant="test"))
            register_projection(db, dict(owner, **self.scope, allow_initiative=False))
            db.execute(
                "INSERT INTO user_profile_state(app_id,tenant_id,user_id,profile_version) VALUES (%s,'test','u',1)",
                (self.app,),
            )
            db.execute(
                "INSERT INTO user_profile_claims(claim_id,app_id,tenant_id,user_id,current_revision) VALUES (%s,%s,'test','u',1)",
                (self.app, self.app),
            )
            db.execute(
                """INSERT INTO user_profile_claim_revisions
              (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
              VALUES (%s,1,1,'active',%s,%s,%s,'deny')""",
                (
                    self.app,
                    Jsonb(
                        {
                            "field": "music.instrument",
                            "value": "альт",
                            "kind": "stated_fact",
                        }
                    ),
                    Jsonb({}),
                    Jsonb({"type": "memory", "proofs": ["proof"]}),
                ),
            )
        with psycopg.connect(self.dsn) as db:
            self.now = db.execute("SELECT clock_timestamp()").fetchone()[0].isoformat()

    def client(self, reuse="1"):
        with patch.dict(
            os.environ,
            COMPANION_SERVICE="user-profile",
            DATABASE_URL=self.dsn,
            PROFILE_REUSE_VIEW_GATE=reuse,
            PROFILE_CREDENTIAL_POOL_SIZE="1",
        ):
            return TestClient(python_app.create_app())

    def view(self, client, **scope):
        return client.post(
            "/v1/users/u/views",
            headers={"Authorization": "Bearer " + self.app},
            json={
                "read_id": uuid4().hex,
                "scope": self.scope | scope,
                "mode": "live",
                "as_of": self.now,
                "known_at": self.now,
            },
        )

    def test_held_through_evidence_and_released_per_request(self):
        for reuse, expected in (("0", 2), ("1", 1)):
            with self.subTest(reuse=reuse):
                self.verify_lifecycle(reuse, expected)

    def verify_lifecycle(self, reuse, expected):
        connections = []
        original = python_app.open_profile_connection

        def observe(*args):
            db = original(*args)
            connections.append(db)
            return db

        def check(*args):
            self.assertEqual(len(connections), expected)
            for db in connections:
                self.assertEqual(db.info.transaction_status, TransactionStatus.IDLE)
            with psycopg.connect(self.dsn, autocommit=True) as control:
                self.assertFalse(try_exclusive(control, self.app))
                self.assertTrue(try_exclusive(control, self.app + "-other"))
            return Evidence("proof", 1)

        with (
            self.client(reuse) as client,
            patch.object(python_app, "open_profile_connection", side_effect=observe),
            patch(
                "services.user_profile.memory_admission.check_evidence",
                side_effect=check,
            ) as checks,
        ):
            response = self.view(client)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(checks.call_count, 2)
            self.assertTrue(all(db.closed for db in connections))
            self.assertEqual(self.view(client, persona="other").status_code, 403)
            self.assertEqual(len(connections), 2 * expected)
            self.assertTrue(all(db.closed for db in connections))
            with psycopg.connect(self.dsn, autocommit=True) as control:
                self.assertTrue(try_exclusive(control, self.app))
                self.assertEqual(self.view(client).status_code, 503)
            self.assertEqual(checks.call_count, 2)

    def test_loss_of_session_or_evidence_denies_release(self):
        with self.client() as client:
            with patch(
                "services.user_profile.memory_admission.check_evidence",
                side_effect=[Evidence("proof", 1), None],
            ):
                self.assertEqual(self.view(client).status_code, 409)
            connections = []
            original = python_app.open_profile_connection

            def observe(*args):
                connections.append(original(*args))
                return connections[-1]

            def lose_gate(*args):
                if checks.call_count == 2:
                    connections[0].close()
                return Evidence("proof", 1)

            with (
                patch.object(
                    python_app, "open_profile_connection", side_effect=observe
                ),
                patch(
                    "services.user_profile.memory_admission.check_evidence",
                    side_effect=lose_gate,
                ) as checks,
            ):
                self.assertEqual(self.view(client).status_code, 503)
                self.assertEqual(len(connections), 1)
            with psycopg.connect(self.dsn, autocommit=True) as control:
                self.assertTrue(try_exclusive(control, self.app))
