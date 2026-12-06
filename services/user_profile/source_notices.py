"""Receive invalidation barriers without trusting a request to define its scope."""
from hashlib import sha256
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.common.subject_scope import SubjectNotAuthorized
from services.user_profile.access import IdempotencyConflict, lock_state


def invalidate(connection, identity, body, key, expected_scope=None):
    digest = sha256(json.dumps(body, sort_keys=True, separators=(',', ':'),
                               ensure_ascii=False).encode()).digest()
    with connection.transaction():
        scope, state = lock_state(connection, identity, body['user'], 'memory.invalidate')
        if expected_scope is not None and expected_scope != scope[:2]:
            raise SubjectNotAuthorized()
        intention = scope + (identity.principal, 'invalidateSource', key)
        connection.execute('''DELETE FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < clock_timestamp()-interval '24 hours' ''', intention)
        receipt = connection.execute('''SELECT body_hash,response FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if receipt:
            if bytes(receipt[0]) != digest:
                raise IdempotencyConflict()
            return receipt[1]
        prior = connection.execute('''SELECT body_hash FROM user_profile_source_events
          WHERE (app_id,tenant_id,user_id,event_id)=(%s,%s,%s,%s)''', scope + (body['event_id'],)).fetchone()
        if prior and bytes(prior[0]) != digest:
            raise IdempotencyConflict()
        version = state[0]
        if prior:
            result_state = 'duplicate'
        else:
            connection.execute('''INSERT INTO user_profile_source_events
              (app_id,tenant_id,user_id,event_id,body_hash) VALUES (%s,%s,%s,%s,%s)''',
              scope + (body['event_id'], digest))
            # A permission change invalidates cached answers, but is not an
            # irreversible deletion of the source. The next read must ask
            # Memory again, including after access is restored.
            if body['action'] != 'access_changed':
                existing = connection.execute('''SELECT source_epoch,source_revision FROM user_profile_source_barriers
                  WHERE (app_id,tenant_id,user_id,source_id)=(%s,%s,%s,%s)''', scope + (body['source_id'],)).fetchone()
                incoming = (body['source_epoch'], body['source_revision'])
                if existing is None or incoming > existing:
                    connection.execute('''INSERT INTO user_profile_source_barriers
                      (app_id,tenant_id,user_id,source_id,source_epoch,source_revision) VALUES (%s,%s,%s,%s,%s,%s)
                      ON CONFLICT (app_id,tenant_id,user_id,source_id) DO UPDATE
                      SET source_epoch=EXCLUDED.source_epoch,source_revision=EXCLUDED.source_revision''',
                      scope + (body['source_id'],) + incoming)
            # Every distinct notice invalidates snapshots, including late events and
            # changed access at the same source revision; only the barrier is monotone.
            version += 1
            connection.execute('''UPDATE user_profile_state SET profile_version=%s
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', (version,) + scope)
            connection.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
              VALUES (%s,%s,%s,%s,%s,'source.invalidated')''', ('evt'+uuid4().hex,) + scope + (version,))
            result_state = 'applied'
        result = {'event_id': body['event_id'], 'state': result_state, 'profile_version': version}
        connection.execute('''INSERT INTO user_profile_intentions
          (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', intention + (digest, Jsonb(result)))
        return result
