"""Local product gateway. Only a server-side mapping selects app credentials."""

import os
import secrets
from contextlib import nullcontext
from hashlib import sha256

from services.common.identity import PostgresCredentialRegistry

from ..contracts import Failure
from ..storage import U
from ..storage.ports import Actor


def hashed(token):
    return sha256(token.encode()).hexdigest()


def server(app):
    if app not in ("a", "b") or os.getenv("COURSES_PILOT") != "1":
        raise Failure(403, "action_denied")
    return os.environ["COURSES_SERVER_" + app.upper()]


def login(db, token):
    session = secrets.token_urlsafe(32)
    if not db.execute(
        """INSERT INTO sessions
        SELECT %s,app_id,tenant_id,subject_id,revision,now()+interval '30 minutes'
        FROM accounts WHERE login_hash=%s AND NOT revoked""",
        (hashed(session), hashed(token)),
    ).rowcount:
        raise Failure(401, "session_expired")
    return session


def resolve(db, session):
    row = db.execute(
        """SELECT s.app_id,s.tenant_id,s.subject_id,s.revision
       FROM sessions s JOIN accounts a USING(app_id,tenant_id,subject_id)
       WHERE session_hash=%s AND s.expires>now() AND s.revision=a.revision AND NOT a.revoked FOR SHARE OF s""",
        (hashed(session),),
    ).fetchone()
    if not row:
        raise Failure(401, "session_expired")
    return authorize(db, *row)


def authorize(db, app, tenant, subject, revision):
    # Re-read the current binding for every check on the caller's transaction.
    # Do not open a second connection or commit the caller's pending work.
    identity = PostgresCredentialRegistry(lambda: nullcontext(db)).authenticate(
        "Bearer " + server(app)
    )
    record = db.execute(
        f"SELECT grants FROM accounts WHERE {U} AND revision=%s AND NOT revoked FOR SHARE",
        (app, tenant, subject, revision),
    ).fetchone()
    if (
        not record
        or not identity
        or identity.app_id != app
        or tenant not in identity.tenants
        or identity.principal != "product"
    ):
        raise Failure(403, "action_denied")
    return Actor(
        app, tenant, subject, identity.permissions.intersection(record[0]), revision
    )


def require(actor, grant):
    if grant not in actor.grants:
        raise Failure(403, "action_denied")
