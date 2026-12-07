"""Subject access settings with CAS, replay and atomic change notifications."""
from hashlib import sha256
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.common.subject_scope import resolve_subject
from services.memory.scope import lock_current_identity


class VersionConflict(Exception):
    def __init__(self, current):
        self.current = current


class IdempotencyConflict(Exception):
    pass


def lock_state(connection, identity, user_id, permission='profile.manage'):
    lock_current_identity(connection, identity)
    tenant = resolve_subject(connection, identity, user_id, permission)
    scope = (identity.app_id, tenant, user_id)
    connection.execute('''INSERT INTO user_profile_state(app_id,tenant_id,user_id) VALUES (%s,%s,%s)
                          ON CONFLICT DO NOTHING''', scope)
    state = connection.execute('''SELECT profile_version,access FROM user_profile_state
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope).fetchone()
    return scope, state


def get_access(connection, identity, user_id, expected_scope=None):
    with connection.transaction():
        scope, state = lock_state(connection, identity, user_id)
        if expected_scope is not None and scope[:2] != expected_scope:
            from services.common.subject_scope import SubjectNotAuthorized
            raise SubjectNotAuthorized()
        return {'profile_version': state[0], 'access': state[1]}


def set_access(connection, identity, user_id, command, key):
    digest = sha256(json.dumps(command, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()
    with connection.transaction():
        scope, state = lock_state(connection, identity, user_id)
        intention = scope + (identity.principal, 'setUserAccess', key)
        connection.execute('''DELETE FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < clock_timestamp()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            return prior[1]
        if command['expected_profile_version'] != state[0]:
            raise VersionConflict(state[0])
        version = state[0] + 1
        connection.execute('''UPDATE user_profile_state SET profile_version=%s,access=%s
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', (version, Jsonb(command['access'])) + scope)
        result = {'profile_version': version, 'access': command['access']}
        connection.execute('''INSERT INTO user_profile_intentions
          (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', intention + (digest, Jsonb(result)))
        connection.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
          VALUES (%s,%s,%s,%s,%s,%s)''', ('evt' + uuid4().hex,) + scope + (version, 'access.changed'))
        return result
