"""Operator-only provision of a profile change notifier for one subject."""
import argparse
import json
import os
from pathlib import Path

from services.common.register import _id


def register_notifier(connection, manifest):
    fields = ('app_id','tenant','principal','user')
    if not isinstance(manifest,dict) or set(manifest) != set(fields):
        raise ValueError('invalid notifier grant')
    for field in fields:
        _id(manifest[field],field)
    app,tenant,principal,user = (manifest[x] for x in fields)
    with connection.transaction():
        allowed = connection.execute('''SELECT 1 FROM credentials c JOIN credential_tenants t
          ON (c.credential_digest,c.app_id)=(t.credential_digest,t.app_id)
          WHERE c.app_id=%s AND c.principal=%s AND t.tenant_id=%s AND c.revoked_at IS NULL
          LIMIT 1''',(app,principal,tenant)).fetchone()
        if not allowed:
            raise ValueError('unknown application, principal, or tenant binding')
        connection.execute('''INSERT INTO memory_profile_notifier_grants(app_id,tenant_id,principal,user_id)
          VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(app,tenant,principal,user))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file',type=Path)
    args=parser.parse_args()
    import psycopg
    with psycopg.connect(os.environ.get('DATABASE_URL', '')) as connection:
        register_notifier(connection,json.loads(args.file.read_text(encoding='utf-8')))
    print('profile notifier grant registered')


if __name__ == '__main__':
    main()
