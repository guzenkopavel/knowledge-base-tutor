"""Pool isolation, auth boundaries and revocation on repeated course turns."""

import os
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psycopg
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from services.common.python_app import create_app
from services.common.tests.test_memory_revocations_integration import (
    DSN,
    MemoryEventFixture,
)
from services.memory.http import (
    TurnInputsRequest,
    check_profile_evidence_http,
    turn_inputs_http,
)


def application(service="memory", read="1", turn="1", profile="1"):
    with patch.dict(
        os.environ,
        COMPANION_SERVICE=service,
        MEMORY_READ_POOL_SIZE=read,
        MEMORY_COURSE_POOL_SIZE=turn,
        PROFILE_CREDENTIAL_POOL_SIZE=profile,
    ):
        return create_app()


class Lifecycle(unittest.TestCase):
    def test_bounds_and_default(self):
        for key in ("read", "turn", "profile"):
            for value in ("-1", "33", "invalid"):
                with self.assertRaises(ValueError):
                    application(
                        "user-profile" if key == "profile" else "memory", **{key: value}
                    )
        for service in ("memory", "user-profile"):
            with (
                patch("psycopg_pool.ConnectionPool") as pool,
                TestClient(application(service, "0", "0", "0")),
            ):
                pool.assert_not_called()

    def test_owner_gates_never_share_a_credential_connection(self):
        app = application("user-profile")
        registry = app.state.credential_registry
        gate = app.state.profile_connector
        with patch("psycopg_pool.ConnectionPool") as pool, TestClient(app):
            self.assertIsNot(app.state.credential_registry, registry)
            self.assertIs(app.state.profile_connector, gate)
            self.assertFalse(hasattr(app.state, "course_turn_connect"))
            self.assertFalse(hasattr(app.state, "address_connect"))
            # Reuse the connection, never a successful auth result.
            connection = Mock()
            pool.return_value.__enter__.return_value.connection.return_value = (
                nullcontext(connection)
            )
            connection.execute.return_value.fetchone.side_effect = [
                ("app", "principal", ["profile.project"], ["test"], 1, {}),
                None,
            ]
            authenticate = app.state.credential_registry.authenticate
            self.assertIsNotNone(authenticate("Bearer synthetic"))
            self.assertIsNone(authenticate("Bearer synthetic"))
            self.assertEqual(connection.execute.call_count, 2)
        self.assertIs(app.state.credential_registry, registry)

    def test_private_pool_and_callback_order(self):
        app = application()
        state = app.state
        default = state.memory_connect
        pools = [Mock(), Mock()]
        for pool in pools:
            pool.__enter__ = Mock(return_value=pool)
            pool.__exit__ = Mock(return_value=False)
        with patch("psycopg_pool.ConnectionPool", side_effect=pools), TestClient(app):
            self.assertIs(state.memory_connect, default)
            self.assertIs(state.evidence_connect, pools[0].connection)
            self.assertIs(state.course_turn_connect, pools[1].connection)
            request = SimpleNamespace(app=app)
            read, turn, identity = object(), object(), object()
            pools[0].connection.return_value = nullcontext(read)
            pools[1].connection.return_value = nullcontext(turn)

            def revalidate(db, who, sid, pid):
                self.assertIs(db, turn)
                with patch("services.memory.profile_evidence.check") as check:
                    check_profile_evidence_http(
                        Mock(model_dump=Mock(return_value={})),
                        request,
                        "app",
                        "tenant",
                        identity,
                    )
                    self.assertIs(check.call_args.args[0], read)
                    self.assertIs(check.call_args.args[1], identity)
                return SimpleNamespace(snapshot="s", dictionary=2), []

            body = TurnInputsRequest(turn_id="course", packet_id="p")
            with (
                patch(
                    "services.memory.turn_inputs.read_turn_inputs",
                    return_value={"inputs": []},
                ) as read_inputs,
                patch(
                    "services.memory.profile_projection_client.revalidate_packet",
                    side_effect=revalidate,
                ),
            ):
                turn_inputs_http("sid", body, request, identity)
                self.assertEqual(read_inputs.call_count, 2)
                for call in read_inputs.call_args_list:
                    self.assertEqual(
                        call.args, (turn, identity, "sid", body.model_dump())
                    )
            with (
                patch.object(
                    state, "memory_connect", return_value=nullcontext(read)
                ) as ordinary,
                patch("services.memory.turn_inputs.read_turn_inputs"),
                patch(
                    "services.memory.profile_projection_client.revalidate_packet",
                    return_value=(None, []),
                ),
            ):
                turn_inputs_http(
                    "sid",
                    TurnInputsRequest(turn_id="other", packet_id="p"),
                    request,
                    identity,
                )
                ordinary.assert_called_once()
                pools[1].connection.side_effect = PoolTimeout("busy")
                with self.assertRaises(HTTPException) as unavailable:
                    turn_inputs_http("sid", body, request, identity)
                self.assertEqual(unavailable.exception.status_code, 503)
                ordinary.assert_called_once()
        self.assertFalse(hasattr(state, "course_turn_connect"))
        self.assertFalse(hasattr(state, "evidence_connect"))
        for pool in pools:
            pool.__exit__.assert_called_once()


class PooledCourseAccess(MemoryEventFixture):
    def test_same_connection_different_scope_revision_and_access(self):
        with patch.dict(
            os.environ, MEMORY_READ_POOL_SIZE="1", MEMORY_COURSE_POOL_SIZE="1"
        ):
            self.restart()
        with self.client:
            self.append("first")
            packet = self.post(
                self.path + "/context",
                {
                    "turn_id": "course",
                    "purpose": "direct_answer",
                    "budget": {"tokens": 1024, "encoding": "o200k_base"},
                },
                "packet",
            )
            body = {"turn_id": "course", "packet_id": packet["packet_id"]}
            path = self.path + "/turn-inputs"
            self.post(path, body, "first-check")
            self.post(path, body, "other", 403, "-foreign")
            self.post(path, body, "writer", 403, "-writer")
            self.post(path, body, "current")
            self.revoke(["first"])
            self.post(path, body, "stale", 409)
            with psycopg.connect(DSN) as db:
                db.execute(
                    "UPDATE credentials SET revoked_at=now() WHERE app_id=%s",
                    (self.token,),
                )
            self.post(path, body, "revoked", 401)
