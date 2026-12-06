"""Erase a profile while retaining non-content replay barriers."""
from hashlib import sha256
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.user_profile.access import IdempotencyConflict, VersionConflict, lock_state


def erase_profile(connection, identity, user, command, key):
    digest = sha256(json.dumps(command, sort_keys=True, separators=(',', ':')).encode()).digest()
    with connection.transaction():
        scope, state = lock_state(connection, identity, user, 'profile.erase')
        intention = scope + (identity.principal, 'eraseUserProfile', key)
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
        # Prevent a delayed prepared confirmation from committing after this
        # erasure. A durable commit already chosen must still be recovered;
        # the erased claim itself is removed below in this same transaction.
        connection.execute('''UPDATE user_profile_confirmation_decisions SET decision='abort'
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND decision='pending' ''', scope)
        connection.execute('''UPDATE user_profile_form_basis SET revoked=true
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', scope)
        connection.execute('''DELETE FROM user_profile_import_items
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', scope)
        connection.execute('''DELETE FROM user_profile_claim_revisions WHERE claim_id IN
          (SELECT claim_id FROM user_profile_claims WHERE (app_id,tenant_id,user_id)=(%s,%s,%s))''', scope)
        connection.execute('DELETE FROM user_profile_claims WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)', scope)
        connection.execute('DELETE FROM user_profile_owner_cursors WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)', scope)
        connection.execute('DELETE FROM user_profile_projection_snapshots WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)', scope)
        connection.execute('DELETE FROM user_profile_intentions WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)', scope)
        connection.execute('''UPDATE user_profile_delegated_receipts SET response=NULL,erased=true
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''',scope)
        version = state[0] + 1
        closed = {'readers': {'mode': 'allowlist', 'personas': []}, 'allow_group': False, 'excluded_fields': []}
        erased_at = connection.execute('''UPDATE user_profile_state SET profile_version=%s,access=%s
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING clock_timestamp()''',
          (version, Jsonb(closed)) + scope).fetchone()[0]
        result = {'profile_version': version, 'state': 'erased', 'erased_at': erased_at.isoformat()}
        connection.execute('''INSERT INTO user_profile_intentions
          (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', intention + (digest, Jsonb(result)))
        connection.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
          VALUES (%s,%s,%s,%s,%s,%s)''', ('evt' + uuid4().hex,) + scope + (version, 'profile.erased'))
        return result
