"""Import only the registered implementation being used."""

import os
from functools import lru_cache
from pathlib import Path

import psycopg

from ..contracts import Failure
from ..storage import connect, digest
from . import Command


def idle_guard(command):
    """Only for idle eviction. The worker reauthorizes every command separately."""
    try:
        with connect() as db:
            row = db.execute(
                """
                SELECT b.app_id,b.tenant_id,b.subject_id
                FROM bindings b JOIN operations o USING(app_id,tenant_id,subject_id,eid,generation)
                JOIN enrollments e USING(app_id,tenant_id,subject_id,eid,generation)
                JOIN accounts a USING(app_id,tenant_id,subject_id)
                WHERE b.eid=%s AND b.generation=%s AND o.op=%s AND b.active
                AND b.adapter='deeptutor' AND a.revision=o.actor_rev AND NOT a.revoked
                AND o.grant_name=ANY(a.grants) AND e.doc->>'transferId' IS NULL
                AND NOT EXISTS (SELECT 1 FROM materials m WHERE m.app_id=b.app_id
                   AND m.tenant_id=b.tenant_id AND m.edition_id=e.doc->>'editionId' AND m.revoked)
            """,
                (command.enrollment_id, command.generation, command.operation_id),
            ).fetchone()
            return bool(row and digest(row) == command.scope)
    except psycopg.Error:
        return False


def default():
    return os.getenv("COURSES_ENGINE", "reference")


@lru_cache
def engine(route):
    if route not in os.getenv("COURSES_ROUTES", "reference").split(","):
        raise Failure(409, "capability_missing")
    if route == "reference":
        from .reference import make_engine
    elif route == "deeptutor":
        from .deeptutor import make_engine

        return make_engine(
            Path(os.environ["COURSES_HOME"]) / route, idle_guard=idle_guard
        )
    else:
        raise Failure(409, "capability_missing")
    return make_engine(Path(os.environ["COURSES_HOME"]) / route)


def command(owner, e, op, action, payload):
    return Command(
        scope=digest(owner),
        enrollment_id=e["enrollmentId"],
        operation_id=op,
        step_id=op,
        generation=e["generation"],
        expected_version=e["version"],
        action=action,
        payload=payload,
    )
