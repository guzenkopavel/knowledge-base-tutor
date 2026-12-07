"""Resolve operator-issued credentials to a single application and principal."""

from dataclasses import dataclass, field
from hashlib import sha256
import hmac
import json
from pathlib import Path


@dataclass(frozen=True)
class Identity:
    app_id: str
    principal: str
    tenants: frozenset[str]
    permissions: frozenset[str]
    config_revision: int = 1
    config: dict = field(default_factory=dict)
    credential_digest: bytes | None = field(default=None, repr=False, compare=False)


class CredentialRegistry:
    def __init__(self, path: Path):
        document = json.loads(path.read_text(encoding="utf-8"))
        self._credentials = {}
        for entry in document["credentials"]:
            digest = entry["sha256"].lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("invalid credential digest")
            if digest in self._credentials:
                raise ValueError("duplicate credential digest")
            identity = Identity(
                app_id=entry["app_id"],
                principal=entry["principal"],
                tenants=frozenset(entry["tenants"]),
                permissions=frozenset(entry["permissions"]),
            )
            if not identity.app_id or not identity.principal or not identity.tenants:
                raise ValueError("credential requires an application, principal and tenant")
            self._credentials[digest] = identity

    def authenticate(self, authorization: str) -> Identity | None:
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token or " " in token:
            return None
        digest = sha256(token.encode("utf-8")).hexdigest()
        for registered, identity in self._credentials.items():
            if hmac.compare_digest(digest, registered):
                return identity
        return None

    @staticmethod
    def permits(identity: Identity, tenant: str, permission: str) -> bool:
        return tenant in identity.tenants and permission in identity.permissions


class PostgresCredentialRegistry:
    """Read current bindings on each request so credential revocation takes effect."""

    def __init__(self, connect):
        self._connect = connect

    def authenticate(self, authorization: str) -> Identity | None:
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token or " " in token:
            return None
        digest = sha256(token.encode("utf-8")).digest()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT c.app_id, c.principal, c.permissions,
                       array_agg(t.tenant_id ORDER BY t.tenant_id),
                       a.config_revision, a.config
                FROM credentials AS c
                JOIN applications AS a ON a.app_id = c.app_id
                JOIN credential_tenants AS t
                  ON t.credential_digest = c.credential_digest
                 AND t.app_id = c.app_id
                WHERE c.credential_digest = %s AND c.revoked_at IS NULL
                GROUP BY c.app_id, c.principal, c.permissions, a.config_revision, a.config
                """,
                (digest,),
            ).fetchone()
        if row is None:
            return None
        return Identity(row[0], row[1], frozenset(row[3]), frozenset(row[2]), row[4], row[5], digest)

    permits = staticmethod(CredentialRegistry.permits)
