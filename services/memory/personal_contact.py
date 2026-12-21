"""Narrowly authorized, idempotent provisioning of a private product contact."""
from hashlib import sha256
import json

from services.common.register import _id
from services.memory.register_contact import register_contact
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict


def provision_contact(connection, identity, body, key):
    if 'memory.contact.provision' not in identity.permissions:
        raise ContactNotAuthorized()
    if set(body) != {'tenant', 'user', 'persona', 'relation'}:
        raise ContactNotAuthorized()
    try:
        for name, value in body.items():
            _id(value, name)
        _id(key, 'key')
    except ValueError:
        raise ContactNotAuthorized() from None
    policy = identity.config.get('personal_contact_provision')
    if not isinstance(policy, dict) or set(policy) != {'enabled', 'tenants', 'personas', 'target_principal', 'agent'}:
        raise ContactNotAuthorized()
    tenants, personas = policy['tenants'], policy['personas']
    target, agent = policy['target_principal'], policy['agent']
    if (policy['enabled'] is not True or not isinstance(tenants, list) or not isinstance(personas, list)
            or not tenants or not personas or len(tenants) > 64 or len(personas) > 64
            or any(not isinstance(value, str) for value in tenants + personas)
            or body['tenant'] not in identity.tenants or body['tenant'] not in tenants
            or body['persona'] not in personas or target == identity.principal):
        raise ContactNotAuthorized()
    try:
        _id(target, 'target principal')
        _id(agent, 'agent')
    except ValueError:
        raise ContactNotAuthorized() from None
    tenant, user, persona, relation = (body[name] for name in ('tenant', 'user', 'persona', 'relation'))
    scope = (identity.app_id, tenant, user, persona, 'web')
    normalized = dict(body, target_principal=target, agent=agent, channel='web', audience='private', branch='main')
    body_hash = sha256(json.dumps(normalized, sort_keys=True, separators=(',', ':')).encode()).digest()
    with connection.transaction():
        lock_current_identity(connection, identity)
        # The key and pair are serialized independently: reused keys cannot race
        # across pairs, and parallel keys for a single pair converge.
        for lock in (['personal-intent', identity.app_id, identity.principal, key], ['personal-contact', *scope]):
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                               (json.dumps(lock, separators=(',', ':')),))
        intention = connection.execute('''SELECT body_hash FROM memory_personal_contact_intentions
          WHERE (app_id,principal,intention_key)=(%s,%s,%s)''', (identity.app_id, identity.principal, key)).fetchone()
        if intention and bytes(intention[0]) != body_hash:
            raise IdempotencyConflict()
        # Separate, already configured receiving principal, with an active tenant credential.
        receiver = connection.execute('''SELECT c.credential_digest FROM credentials c JOIN credential_tenants t
          ON (c.credential_digest,c.app_id)=(t.credential_digest,t.app_id)
          WHERE c.app_id=%s AND c.principal=%s AND t.tenant_id=%s AND c.revoked_at IS NULL
          AND 'session.open'=ANY(c.permissions) LIMIT 1 FOR SHARE OF c,t''',
          (identity.app_id, target, tenant)).fetchone()
        if not receiver:
            raise ContactNotAuthorized()
        existing = connection.execute('''SELECT target_principal,agent_id,relation_id FROM memory_personal_contacts
          WHERE (app_id,tenant_id,user_id,persona_id,channel)=(%s,%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if existing:
            if tuple(existing) != (target, agent, relation):
                raise ContactNotAuthorized()
            bound = connection.execute('''SELECT r.relation_id FROM memory_relationships r
              JOIN memory_contact_grants c USING(app_id,tenant_id,user_id,persona_id)
              JOIN memory_scope_grants s USING(app_id,tenant_id,principal,user_id,persona_id,channel,audience)
              WHERE (r.app_id,r.tenant_id,r.user_id,r.persona_id,c.channel,c.audience,c.principal,s.scene_key,s.branch)
                    =(%s,%s,%s,%s,'web','private',%s,'','main') FOR SHARE OF r,c,s''',
              (identity.app_id,tenant,user,persona,target)).fetchone()
            if not bound or bound[0] != relation:
                raise ContactNotAuthorized()
            speakers = connection.execute('''SELECT role,speaker FROM memory_speaker_grants
              WHERE (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
                    =(%s,%s,%s,%s,%s,'web','private','','main') FOR SHARE''',
              (identity.app_id,tenant,target,user,persona)).fetchall()
            if not {('user', user), ('persona', persona), ('agent', agent)} <= set(speakers):
                raise ContactNotAuthorized()
        else:
            # Never adopt a pre-existing pair, even if a caller guesses its IDs.
            inserted = connection.execute('''INSERT INTO memory_relationships
              (app_id,tenant_id,user_id,persona_id,relation_id) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT DO NOTHING RETURNING relation_id''',
              (identity.app_id,tenant,user,persona,relation)).fetchone()
            if not inserted:
                raise ContactNotAuthorized()
            register_contact(connection, {'app_id': identity.app_id, 'tenant': tenant, 'principal': target,
                'user': user, 'persona': persona, 'relation': relation, 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': user}, {'role': 'persona', 'id': persona},
                             {'role': 'agent', 'id': agent}]})
            connection.execute('''INSERT INTO memory_personal_contacts
              (app_id,tenant_id,user_id,persona_id,channel,target_principal,agent_id,relation_id)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', scope+(target,agent,relation))
        if not intention:
            connection.execute('''INSERT INTO memory_personal_contact_intentions
              (app_id,principal,intention_key,body_hash,tenant_id,user_id,persona_id,channel)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
              (identity.app_id,identity.principal,key,body_hash,tenant,user,persona,'web'))
        return {'user': user, 'persona': persona, 'relation': relation, 'channel': 'web', 'audience': 'private'}
