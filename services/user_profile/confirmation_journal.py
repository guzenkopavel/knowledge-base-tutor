"""Durable coordination primitives for owner confirmation.

Caller holds the session guard while preparing a source and deciding locally.
The commit decision and claim mutation MUST share one database transaction.
Unresolved pending rows can be aborted only after acquiring the same guard.
"""
from contextlib import contextmanager
from hashlib import sha256
import json

from psycopg.pq import TransactionStatus

from services.user_profile.access import IdempotencyConflict


def canonical_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=False).encode()).digest()


def intent_id(scope, principal, key):
    # The key is private, but its stable digest scopes concurrent retries.
    return 'confirm-' + canonical_hash([*scope, principal, key]).hex()


def _lock_name(scope, principal, key):
    return 'profile-confirm-v1:' + canonical_hash([*scope, principal, key]).hex()


def _require_transaction(connection):
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError('confirmation journal requires an active transaction')


@contextmanager
def coordinator_guard(connection, scope, principal, key, *, wait=True):
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('guard needs an idle autocommit connection')
    name = _lock_name(scope, principal, key)
    if wait:
        connection.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))', (name,))
        acquired = True
    else:
        acquired = connection.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))', (name,)).fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))', (name,))


def register(connection, scope, principal, key, claim_id, command_hash, evidence_hash):
    """Insert or retrieve an immutable, scope-bound recovery record in a transaction."""
    _require_transaction(connection)
    if len(command_hash) != 32 or len(evidence_hash) != 32:
        raise ValueError('invalid digest')
    operation = scope + (principal, key)
    ident = intent_id(scope, principal, key)
    connection.execute('''INSERT INTO user_profile_confirmation_decisions
      (app_id,tenant_id,user_id,principal,intention_key,claim_id,intent_id,command_hash,evidence_hash)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
      operation + (claim_id, ident, command_hash, evidence_hash))
    row = connection.execute('''SELECT claim_id,intent_id,command_hash,evidence_hash,decision,resolved_at
      FROM user_profile_confirmation_decisions
      WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) FOR UPDATE''', operation).fetchone()
    if (not row or row[0] != claim_id or row[1] != ident or bytes(row[2]) != command_hash
            or bytes(row[3]) != evidence_hash):
        raise IdempotencyConflict()
    return row[1], row[4], row[5]


def decide(connection, scope, principal, key, decision):
    _require_transaction(connection)
    if decision not in ('commit', 'abort'):
        raise ValueError('invalid decision')
    operation = scope + (principal, key)
    row = connection.execute('''SELECT decision FROM user_profile_confirmation_decisions
      WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) FOR UPDATE''', operation).fetchone()
    if not row or row[0] not in ('pending', decision):
        raise IdempotencyConflict()
    if row[0] == 'pending':
        connection.execute('''UPDATE user_profile_confirmation_decisions SET decision=%s
          WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s)''',
          (decision,) + operation)


def resolved(connection, scope, principal, key, decision):
    _require_transaction(connection)
    if decision not in ('commit', 'abort'):
        raise ValueError('invalid decision')
    row = connection.execute('''UPDATE user_profile_confirmation_decisions SET resolved_at=COALESCE(resolved_at,clock_timestamp())
      WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) AND decision=%s
      RETURNING resolved_at''', scope + (principal, key, decision)).fetchone()
    if not row:
        raise IdempotencyConflict()
    return row[0]
