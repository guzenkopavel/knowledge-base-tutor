import json
import os
from hashlib import sha256
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb as J

from ..contracts import Failure
from .ports import Actor

S = "app_id=%s AND tenant_id=%s"
U = S + " AND subject_id=%s"
E = U + " AND eid=%s"


def uid():
    return str(uuid4())


def digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def connect():
    if os.getenv("COURSES_PILOT") == "1" and os.getenv("LEARNING_LAB_POOL") == "1":
        from services.common.pilot_pool import connection

        return connection(
            os.environ["COURSES_DSN"], int(os.getenv("COURSES_DB_TIMEOUT", "30"))
        )
    return psycopg.connect(
        os.environ["COURSES_DSN"],
        connect_timeout=int(os.getenv("COURSES_DB_TIMEOUT", "4")),
    )


def one(cursor):
    row = cursor.fetchone()
    if not row:
        raise Failure()
    return row[0]


class Store:
    def __init__(self, db, actor: Actor):
        self.db = db
        self.q = db.execute
        self.actor = actor
        self.u = actor.owner
        self.s = actor.scope

    def edition(self, edition_id):
        return one(
            self.q(
                f"SELECT manifest FROM editions WHERE {S} AND edition_id=%s",
                (*self.s, edition_id),
            )
        )

    def material(self, edition_id, source):
        one(
            self.q(
                f"SELECT 1 FROM materials WHERE {S} AND edition_id=%s AND source=%s AND NOT revoked FOR SHARE",
                (*self.s, edition_id, source),
            )
        )
        m = self.edition(edition_id)
        fragment = next(
            l["source"] for l in m["lessons"] if l["source"]["id"] == source
        )
        return {"edition": m["edition"], "source": source, "text": fragment["text"]}

    def accessible(self, edition_id):
        rows = self.q(
            f"SELECT revoked FROM materials WHERE {S} AND edition_id=%s FOR SHARE",
            (*self.s, edition_id),
        ).fetchall()
        return bool(rows) and not any(r[0] for r in rows)

    def load(self, enrollment_id, *, lock=False):
        return one(
            self.q(
                f"SELECT doc FROM enrollments WHERE {E}"
                + (" FOR UPDATE" if lock else ""),
                (*self.u, enrollment_id),
            )
        )

    def save(self, enrollment, event, operation_id):
        e = enrollment
        key = (*self.u, e["enrollmentId"])
        e["version"] += 1
        if not self.q(
            f"UPDATE enrollments SET doc=%s,version=%s,generation=%s WHERE {E} AND version=%s",
            (J(e), e["version"], e["generation"], *key, e["version"] - 1),
        ).rowcount:
            raise Failure(412, "stale_version")
        self.q(
            "INSERT INTO events VALUES (%s,%s,%s,%s,%s,%s,%s,%s,DEFAULT)",
            (*key, e["version"], e["generation"], event, operation_id),
        )

    def lookup(self, key):
        row = self.q(
            f"SELECT receipt FROM operations WHERE {U} AND key_hash=%s",
            (*self.u, digest(key)),
        ).fetchone()
        return row[0] if row else None

    def enqueue(self, operation_id, enrollment, action, payload):
        self.q(
            "INSERT INTO evidence(op,payload) VALUES(%s,%s)", (operation_id, J(payload))
        )
        self.q("INSERT INTO outbox(op,action) VALUES(%s,%s)", (operation_id, action))
        enrollment["pendingOperation"] = operation_id
