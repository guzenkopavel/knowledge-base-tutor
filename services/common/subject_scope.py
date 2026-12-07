"""Resolve operator-provisioned user bindings in an individual service database."""
from services.common.identity import Identity


class SubjectNotAuthorized(Exception):
    """Absent and ambiguous scopes are deliberately indistinguishable."""


def resolve_subject(connection, identity: Identity, user_id: str, permission: str) -> str:
    if permission not in identity.permissions or not identity.tenants:
        raise SubjectNotAuthorized()
    rows = connection.execute("""
      SELECT tenant_id FROM service_subject_grants
      WHERE app_id=%s AND tenant_id = ANY(%s) AND principal=%s AND user_id=%s
      ORDER BY tenant_id LIMIT 2 FOR SHARE
    """, (identity.app_id, sorted(identity.tenants), identity.principal, user_id)).fetchall()
    if len(rows) != 1:
        raise SubjectNotAuthorized()
    return rows[0][0]
