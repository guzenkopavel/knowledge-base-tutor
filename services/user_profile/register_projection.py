"""Operator provisioning for a specifically authorized profile recipient."""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from services.common.register import _id


def register_projection(connection, manifest, *, revoke=False):
    required = {'app_id', 'tenant', 'principal', 'user', 'persona', 'relation', 'channel',
                'audience', 'scene', 'branch', 'allow_initiative'}
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise ValueError('invalid projection grant')
    for name in ('app_id', 'tenant', 'principal', 'user', 'persona', 'relation', 'channel', 'branch'):
        _id(manifest[name], name)
    if manifest['scene'] is not None:
        _id(manifest['scene'], 'scene')
    if manifest['audience'] not in ('private', 'group') or type(manifest['allow_initiative']) is not bool:
        raise ValueError('invalid audience or initiative')
    args = tuple(manifest[k] for k in ('app_id', 'tenant', 'principal', 'user', 'persona', 'relation',
                                      'channel', 'audience')) + (manifest['scene'] or '', manifest['branch'])
    with connection.transaction():
        from services.user_profile.request_gate import guard_operator
        guard_operator(connection, manifest['app_id'])
        if revoke:
            connection.execute('''DELETE FROM user_profile_projection_grants WHERE
              (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
              =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''', args)
        else:
            connection.execute('''INSERT INTO user_profile_projection_grants
              (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch,allow_initiative,grant_version)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
              ON CONFLICT (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
              DO UPDATE SET allow_initiative=excluded.allow_initiative,grant_version=excluded.grant_version''',
              args + (manifest['allow_initiative'], uuid4().hex))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['register', 'revoke'])
    parser.add_argument('file', type=Path)
    args = parser.parse_args()
    from services.user_profile.operator_authority import operator_connection
    manifest = json.loads(args.file.read_text(encoding='utf-8'))
    app = _id(manifest.get('app_id') if isinstance(manifest,dict) else None, 'app_id')
    with operator_connection(app) as connection:
        register_projection(connection, manifest, revoke=args.operation == 'revoke')
    print('projection grant updated')


if __name__ == '__main__':
    main()
