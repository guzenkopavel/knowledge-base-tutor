"""Application credentials and delegated subjects are checked inside each request."""

from contextlib import nullcontext
from dataclasses import dataclass, replace

from services.common.identity import PostgresCredentialRegistry
from services.common.subject_scope import SubjectNotAuthorized, resolve_subject


@dataclass(frozen=True)
class Actor:
    app: str
    tenant: str
    subject: str
    principal: str
    permissions: frozenset[str]


class Failure(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def authenticate(db, authorization: str, tenant: str, subject: str, permission: str):
    if not authorization or len(authorization) > 8192:
        raise Failure(401, "unauthenticated")
    identity = PostgresCredentialRegistry(lambda: nullcontext(db)).authenticate(
        authorization
    )
    if identity is None:
        raise Failure(401, "unauthenticated")
    if not PostgresCredentialRegistry.permits(identity, tenant, permission):
        raise Failure(403, "forbidden")

    # Hold the actual credential and the selected tenant binding through commit.
    # A revoke or permissions change between registry lookup and this lock wins.
    row = db.execute(
        """SELECT c.permissions FROM credentials c
           JOIN credential_tenants t USING (app_id,credential_digest)
           WHERE c.credential_digest=%s AND c.app_id=%s AND c.principal=%s
             AND c.revoked_at IS NULL AND t.tenant_id=%s FOR SHARE OF c,t""",
        (identity.credential_digest, identity.app_id, identity.principal, tenant),
    ).fetchone()
    if row is None or frozenset(row[0]) != identity.permissions:
        raise Failure(403, "forbidden")
    if subject:
        try:
            resolve_subject(
                db, replace(identity, tenants=frozenset([tenant])), subject, permission
            )
        except SubjectNotAuthorized:
            raise Failure(403, "forbidden") from None
    return Actor(
        identity.app_id, tenant, subject, identity.principal, identity.permissions
    )
