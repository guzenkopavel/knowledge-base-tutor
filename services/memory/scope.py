"""Resolve trusted contact grants; request selectors alone confer no authority."""
from dataclasses import dataclass

from services.common.identity import Identity


@dataclass(frozen=True)
class Contact:
    app_id: str
    tenant_id: str
    user_id: str
    persona_id: str
    relation_id: str
    channel: str
    audience: str


class ContactNotAuthorized(Exception):
    """Includes absent and ambiguous bindings to avoid exposing other scopes."""


def lock_current_identity(connection, identity: Identity):
    """Keep a checked credential and its configuration stable until commit."""
    if identity.credential_digest is None:
        raise ContactNotAuthorized()
    app = connection.execute('SELECT config_revision FROM applications WHERE app_id=%s FOR SHARE',
                             (identity.app_id,)).fetchone()
    cred = connection.execute('''SELECT app_id,principal,permissions,revoked_at FROM credentials
      WHERE credential_digest=%s FOR SHARE''', (identity.credential_digest,)).fetchone()
    if (not app or app[0] != identity.config_revision or not cred or cred[0] != identity.app_id
            or cred[1] != identity.principal or cred[3] is not None or frozenset(cred[2]) != identity.permissions):
        raise ContactNotAuthorized()
    tenants = connection.execute('''SELECT tenant_id FROM credential_tenants
      WHERE credential_digest=%s AND app_id=%s FOR SHARE''', (identity.credential_digest, identity.app_id)).fetchall()
    if frozenset(row[0] for row in tenants) != identity.tenants:
        raise ContactNotAuthorized()


def resolve_contact(connection, identity: Identity, *, user: str, persona: str,
                    channel: str, audience: str) -> Contact:
    if "session.open" not in identity.permissions or not identity.tenants:
        raise ContactNotAuthorized()
    rows = connection.execute("""
        SELECT g.tenant_id, r.relation_id
        FROM memory_contact_grants g
        JOIN memory_relationships r
          ON (r.app_id,r.tenant_id,r.user_id,r.persona_id) =
             (g.app_id,g.tenant_id,g.user_id,g.persona_id)
        WHERE g.app_id=%s AND g.tenant_id = ANY(%s) AND g.principal=%s
          AND g.user_id=%s AND g.persona_id=%s AND g.channel=%s AND g.audience=%s
        ORDER BY g.tenant_id LIMIT 2
    """, (identity.app_id, sorted(identity.tenants), identity.principal,
           user, persona, channel, audience)).fetchall()
    if len(rows) != 1:
        raise ContactNotAuthorized()
    return Contact(identity.app_id, rows[0][0], user, persona, rows[0][1], channel, audience)
