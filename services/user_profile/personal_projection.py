"""Prepare a narrow personal Profile recipient without reviving old grants."""
from hashlib import sha256
import json

from psycopg.types.json import Jsonb

from services.common.register import _id, _ids
from services.common.register_subject import register_subject
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.user_profile.access import IdempotencyConflict
from services.user_profile.register_projection import register_projection


def provision_projection(connection, identity, body, key):
    if 'profile.personal.provision' not in identity.permissions or set(body) != {'tenant', 'user', 'persona', 'relation'}:
        raise ContactNotAuthorized()
    try:
        for name, value in body.items():
            _id(value, name)
        _id(key, 'key')
        policy = identity.config['personal_profile_provision']
        if not isinstance(policy, dict) or set(policy) != {
                'enabled', 'tenants', 'personas', 'reader', 'writer', 'notice', 'fields', 'initiative'}:
            raise ValueError()
        tenants = _ids(policy['tenants'], 'tenants', nonempty=True)
        personas = _ids(policy['personas'], 'personas', nonempty=True)
        fields = _ids(policy['fields'], 'fields', nonempty=True)
        roles = {name: _id(policy[name], name) for name in ('reader', 'writer', 'notice')}
        if (policy['enabled'] is not True or type(policy['initiative']) is not bool
                or len(tenants) > 64 or len(personas) > 64 or len(fields) > 100
                or body['tenant'] not in identity.tenants or body['tenant'] not in tenants
                or body['persona'] not in personas or identity.principal in roles.values()):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise ContactNotAuthorized() from None

    app, tenant, user, persona, relation = (identity.app_id, body['tenant'], body['user'], body['persona'], body['relation'])
    normalized = dict(body, roles=roles, fields=fields, initiative=policy['initiative'],
                      channel='web', audience='private', branch='main')
    digest = sha256(json.dumps(normalized, sort_keys=True, separators=(',', ':')).encode()).digest()
    principals = sorted(set(roles.values()))
    with connection.transaction():
        # profile_connect has already resolved and fenced the selected storage owner;
        # this additionally fences the credential and policy on that same owner.
        lock_current_identity(connection, identity)
        for lock in (['personal-intent', app, identity.principal, key], ['personal-subject', app, tenant, user],
                     ['personal-projection', app, tenant, user, persona]):
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                               (json.dumps(lock, separators=(',', ':')),))
        prior = connection.execute('''SELECT body_hash FROM user_profile_personal_intentions
          WHERE (app_id,principal,intention_key)=(%s,%s,%s)''', (app, identity.principal, key)).fetchone()
        if prior and bytes(prior[0]) != digest:
            raise IdempotencyConflict()
        for name, needed in (('reader', ['profile.project']), ('writer', ['profile.write', 'profile.delegate']),
                             ('notice', ['memory.invalidate'])):
            active = connection.execute('''SELECT c.credential_digest FROM credentials c JOIN credential_tenants t
              ON (c.credential_digest,c.app_id)=(t.credential_digest,t.app_id)
              WHERE c.app_id=%s AND c.principal=%s AND t.tenant_id=%s AND c.revoked_at IS NULL
                AND c.permissions @> %s::text[] LIMIT 1 FOR SHARE OF c,t''',
              (app, roles[name], tenant, needed)).fetchone()
            if not active:
                raise ContactNotAuthorized()
        dictionary = connection.execute('''SELECT fields FROM profile_dictionary_revisions
          WHERE app_id=%s AND is_current FOR SHARE''', (app,)).fetchone()
        if not dictionary or not set(fields) <= {entry['field'] for entry in dictionary[0]}:
            raise ContactNotAuthorized()

        subject = connection.execute('''SELECT principals FROM user_profile_personal_subjects
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', (app, tenant, user)).fetchone()
        if subject:
            if subject[0] != principals or not connection.execute('''SELECT 1 FROM user_profile_state
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', (app, tenant, user)).fetchone():
                raise ContactNotAuthorized()
            found = connection.execute('''SELECT principal FROM service_subject_grants
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND principal=ANY(%s) FOR SHARE''',
              (app, tenant, user, principals)).fetchall()
            if {row[0] for row in found} != set(principals):
                raise ContactNotAuthorized()
        else:
            # Never adopt a pre-existing Profile subject or grant by guessing its ID.
            if connection.execute('''SELECT 1 FROM user_profile_state WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)
              UNION ALL SELECT 1 FROM service_subject_grants WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) LIMIT 1''',
              (app, tenant, user, app, tenant, user)).fetchone():
                raise ContactNotAuthorized()
            for principal in principals:
                register_subject(connection, {'app_id': app, 'tenant': tenant, 'principal': principal, 'user': user})
            connection.execute('INSERT INTO user_profile_state(app_id,tenant_id,user_id) VALUES (%s,%s,%s)',
                               (app, tenant, user))
            connection.execute('''INSERT INTO user_profile_personal_subjects(app_id,tenant_id,user_id,principals)
              VALUES (%s,%s,%s,%s)''', (app, tenant, user, Jsonb(principals)))

        existing = connection.execute('''SELECT relation_id,reader,allowed_fields,allow_initiative,grant_version
          FROM user_profile_personal_projections WHERE (app_id,tenant_id,user_id,persona)=(%s,%s,%s,%s) FOR SHARE''',
          (app, tenant, user, persona)).fetchone()
        grant_args = (app, tenant, roles['reader'], user, persona, relation, 'web', 'private', '', 'main')
        if existing:
            grant = connection.execute('''SELECT allow_initiative,allowed_fields,grant_version
              FROM user_profile_projection_grants WHERE
              (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
              =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''', grant_args).fetchone()
            if (existing[:4] != (relation, roles['reader'], fields, policy['initiative'])
                    or not grant or grant != (policy['initiative'], fields, existing[4])):
                raise ContactNotAuthorized()
        else:
            if connection.execute('''SELECT 1 FROM user_profile_projection_grants
              WHERE (app_id,tenant_id,user_id,persona)=(%s,%s,%s,%s) LIMIT 1''', (app, tenant, user, persona)).fetchone():
                raise ContactNotAuthorized()
            register_projection(connection, {'app_id': app, 'tenant': tenant, 'principal': roles['reader'],
                'user': user, 'persona': persona, 'relation': relation, 'channel': 'web', 'audience': 'private',
                'scene': None, 'branch': 'main', 'allow_initiative': policy['initiative']})
            version = connection.execute('''UPDATE user_profile_projection_grants SET allowed_fields=%s WHERE
              (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
              =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING grant_version''', (Jsonb(fields),) + grant_args).fetchone()[0]
            connection.execute('''INSERT INTO user_profile_personal_projections
              (app_id,tenant_id,user_id,persona,relation_id,reader,allowed_fields,allow_initiative,grant_version)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (app, tenant, user, persona, relation, roles['reader'], Jsonb(fields), policy['initiative'], version))
        if not prior:
            connection.execute('''INSERT INTO user_profile_personal_intentions(app_id,principal,intention_key,body_hash)
              VALUES (%s,%s,%s,%s)''', (app, identity.principal, key, digest))
        return {'tenant': tenant, 'user': user, 'persona': persona, 'relation': relation,
                'channel': 'web', 'audience': 'private'}
