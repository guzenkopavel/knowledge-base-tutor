"""Provision and validate immutable, subject-specific trusted import evidence."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from services.common.register import _id
from services.user_profile.claim_models import ClaimInput


def value_digest(fact, qualifier):
    value = json.dumps([fact, qualifier], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return sha256(value.encode()).digest()


def basis_digest(basis):
    value = json.dumps(['import', basis['import_id'], basis['item_id'], basis['source_revision']],
                       separators=(',', ':'), ensure_ascii=False)
    return sha256(value.encode()).digest()


def import_is_valid(connection, scope, basis, fact, qualifier, principal=None, audience=None):
    row = connection.execute('''SELECT principal,value_digest,revoked,allow_group FROM user_profile_import_items
      WHERE (app_id,tenant_id,user_id,import_id,item_id,source_revision)=(%s,%s,%s,%s,%s,%s) FOR SHARE''',
      scope + (basis['import_id'], basis['item_id'], basis['source_revision'])).fetchone()
    return bool(row and not row[2] and (principal is None or principal == row[0])
                and bytes(row[1]) == value_digest(fact, qualifier)
                and (audience != 'group' or row[3]))


def provision(connection, manifest):
    required = {'app_id', 'tenant', 'user', 'principal', 'input'}
    if not isinstance(manifest, dict) or not required <= set(manifest) or set(manifest) - required - {'allow_group'}:
        raise ValueError('invalid import manifest')
    allow_group = manifest.get('allow_group', False)
    if type(allow_group) is not bool:
        raise ValueError('invalid import audience')
    for name in ('app_id', 'tenant', 'user', 'principal'):
        _id(manifest[name], name)
    input_ = ClaimInput.model_validate(manifest['input']).model_dump(mode='json', by_alias=True, exclude_none=True)
    basis = input_['basis']
    if basis['type'] != 'import':
        raise ValueError('import basis required')
    scope = tuple(manifest[k] for k in ('app_id', 'tenant', 'user'))
    args = scope + (basis['import_id'], basis['item_id'], basis['source_revision'])
    with connection.transaction():
        connection.execute('''SELECT profile_version FROM user_profile_state
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope).fetchone()
        if connection.execute('''SELECT 1 FROM user_profile_form_basis
          WHERE (app_id,tenant_id,user_id,basis_hash)=(%s,%s,%s,%s) AND revoked''',
          scope + (basis_digest(basis),)).fetchone():
            raise ValueError('import revision revoked')
        row = connection.execute('''SELECT principal,value_digest,revoked,allow_group FROM user_profile_import_items
          WHERE (app_id,tenant_id,user_id,import_id,item_id,source_revision)=(%s,%s,%s,%s,%s,%s) FOR UPDATE''', args).fetchone()
        digest = value_digest(input_['fact'], input_.get('qualifier', {}))
        if row:
            if row[0] != manifest['principal'] or bytes(row[1]) != digest or row[2] or row[3] != allow_group:
                raise ValueError('import revision already registered or revoked')
            return
        connection.execute('''INSERT INTO user_profile_import_items
          (app_id,tenant_id,user_id,import_id,item_id,source_revision,principal,value_digest,allow_group)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''', args + (manifest['principal'], digest, allow_group))


def revoke(connection, manifest):
    required = {'app_id', 'tenant', 'user', 'import_id', 'item_id', 'source_revision'}
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise ValueError('invalid revocation manifest')
    for name in required - {'source_revision'}:
        _id(manifest[name], name)
    revision = manifest['source_revision']
    if type(revision) is not int or not 1 <= revision <= 2147483647:
        raise ValueError('invalid source revision')
    scope = tuple(manifest[k] for k in ('app_id', 'tenant', 'user'))
    args = scope + (manifest['import_id'], manifest['item_id'], revision)
    with connection.transaction():
        state = connection.execute('''SELECT profile_version FROM user_profile_state
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope).fetchone()
        updated = connection.execute('''UPDATE user_profile_import_items SET revoked=true
          WHERE (app_id,tenant_id,user_id,import_id,item_id,source_revision)=(%s,%s,%s,%s,%s,%s)
            AND NOT revoked RETURNING 1''', args).fetchone()
        if updated and state:
            version = state[0] + 1
            groups = connection.execute('''SELECT DISTINCT r.fact->>'field',r.qualifier
              FROM user_profile_claims c JOIN user_profile_claim_revisions r
                ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
              WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
                AND r.basis->>'type'='import' AND r.basis->>'import_id'=%s
                AND r.basis->>'item_id'=%s AND (r.basis->>'source_revision')::integer=%s''', args).fetchall()
            from services.user_profile.claims import reconcile_group
            for field, qualifier in groups:
                reconcile_group(connection, scope, field, qualifier, version)
            connection.execute('''UPDATE user_profile_state SET profile_version=%s
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', (version,) + scope)
            connection.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
              VALUES (%s,%s,%s,%s,%s,'import.revoked')''', ('evt' + uuid4().hex,) + scope + (version,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['register', 'revoke'])
    parser.add_argument('file', type=Path)
    args = parser.parse_args()
    import psycopg
    with psycopg.connect(os.environ.get('DATABASE_URL', '')) as connection:
        manifest = json.loads(args.file.read_text(encoding='utf-8'))
        (provision if args.operation == 'register' else revoke)(connection, manifest)
    print('import evidence registered')


if __name__ == '__main__':
    main()
