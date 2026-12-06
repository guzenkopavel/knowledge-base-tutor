"""Operator-only creation of a subject binding in a profile owner's database."""
import argparse
import json
import os
from pathlib import Path

from services.common.register import _id


def register_subject(connection, manifest):
    fields = {"app_id", "tenant", "principal", "user"}
    if not isinstance(manifest, dict) or set(manifest) != fields:
        raise ValueError("invalid subject fields")
    for field in fields:
        _id(manifest[field], field)
    app, tenant, principal, user = (manifest[k] for k in ("app_id", "tenant", "principal", "user"))
    with connection.transaction():
        from services.user_profile.request_gate import guard_operator
        guard_operator(connection, app)
        active = connection.execute("""
          SELECT 1 FROM credentials c JOIN credential_tenants t
            ON (c.credential_digest,c.app_id) = (t.credential_digest,t.app_id)
          WHERE c.app_id=%s AND c.principal=%s AND t.tenant_id=%s AND c.revoked_at IS NULL
          LIMIT 1
        """, (app, principal, tenant)).fetchone()
        if not active:
            raise ValueError("unknown application, principal, or tenant binding")
        connection.execute("INSERT INTO service_subject_grants VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                           (app, tenant, principal, user))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    from services.user_profile.operator_authority import operator_connection
    manifest = json.loads(args.file.read_text(encoding="utf-8"))
    app = _id(manifest.get('app_id') if isinstance(manifest,dict) else None, 'app_id')
    with operator_connection(app) as connection:
        register_subject(connection, manifest)
    print("subject binding registered")


if __name__ == "__main__":
    main()
