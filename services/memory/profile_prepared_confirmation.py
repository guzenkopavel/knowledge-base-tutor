"""Memory participant for durable confirmation coordination.

The authenticated Profile coordinator durably chooses commit or abort in its
own database and recovers unresolved decisions after crashes.
"""
from hashlib import sha256
import json
import time

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

from services.memory.profile_confirmation import ConfirmationConflict
from services.memory.profile_evidence import check_ingest
from services.memory.scope import ContactNotAuthorized, lock_current_identity


def _prefix(app, tenant, principal, body):
    key = json.dumps([app, tenant, body['user'], principal, body['intent_id']],
                     separators=(',', ':'), ensure_ascii=False).encode()
    return 'pc1-' + sha256(key).hexdigest() + '-'


def _identifiers(app, tenant, principal, body):
    command = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    digest = sha256(command).digest()
    prefix = _prefix(app, tenant, principal, body)
    return prefix, prefix + digest.hex(), digest


def _authorize(connection, identity, app, tenant):
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('participant needs an idle autocommit connection')
    if 'profile.confirm_evidence' not in identity.permissions:
        raise ContactNotAuthorized()
    with connection.transaction():
        lock_current_identity(connection, identity)
        if app != identity.app_id or tenant not in identity.tenants:
            raise ContactNotAuthorized()


def _receipt(connection, identity, app, tenant, body, digest):
    row = connection.execute('''SELECT request_hash FROM memory_profile_prepared_receipts
      WHERE (app_id,tenant_id,user_id,principal,intent_id)=(%s,%s,%s,%s,%s)''',
      (app, tenant, body['user'], identity.principal, body['intent_id'])).fetchone()
    if row and bytes(row[0]) != digest:
        raise ConfirmationConflict()
    return bool(row)


def _prepared(connection, prefix):
    return [row[0] for row in connection.execute('''SELECT gid FROM pg_prepared_xacts
      WHERE database=current_database() AND owner=current_user AND left(gid,%s)=%s''',
      (len(prefix), prefix)).fetchall()]


def _abort_receipt(connection, identity, app, tenant, body, digest):
    row=connection.execute('''SELECT request_hash FROM memory_profile_prepared_aborts
      WHERE (app_id,tenant_id,user_id,principal,intent_id)=(%s,%s,%s,%s,%s)''',
      (app,tenant,body['user'],identity.principal,body['intent_id'])).fetchone()
    if row and bytes(row[0]) != digest:
        raise ConfirmationConflict()
    return bool(row)


def _lock_intent(connection, identity, app, tenant, body):
    key=(app,tenant,body['user'],identity.principal,body['intent_id'])
    encoded=json.dumps(['prepared-v1',*key],separators=(',', ':'),ensure_ascii=False)
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',(encoded,))
    return key


def _fence_abort(connection, identity, app, tenant, body, digest):
    # The lock also covers prepare requests that have not reached PREPARE yet.
    # A timeout means unresolved, never a successful abort.
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout = '2s'")
        lock_current_identity(connection,identity)
        key=_lock_intent(connection,identity,app,tenant,body)
        if _receipt(connection,identity,app,tenant,body,digest):
            raise ConfirmationConflict()
        if not _abort_receipt(connection,identity,app,tenant,body,digest):
            connection.execute('''INSERT INTO memory_profile_prepared_aborts
              (app_id,tenant_id,user_id,principal,intent_id,request_hash) VALUES (%s,%s,%s,%s,%s,%s)''',
              key+(digest,))
    return 'aborted'


def _admit(connection, identity, app, tenant, body, digest):
    """Run inside the transaction that will be prepared."""
    lock_current_identity(connection, identity)
    if app != identity.app_id or tenant not in identity.tenants:
        raise ContactNotAuthorized()
    key=_lock_intent(connection,identity,app,tenant,body)
    if _abort_receipt(connection,identity,app,tenant,body,digest):
        return 'aborted'
    if _receipt(connection,identity,app,tenant,body,digest):
        return 'committed'
    now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
    for proof in body['proofs']:
        check={'user':body['user'],'proof':proof,'fact':body['fact'],'qualifier':body['qualifier'],
               'as_of':now,'known_at':now}
        if check_ingest(connection,identity,check,app,tenant,'read')['eligible']:
            connection.execute('''INSERT INTO memory_profile_prepared_receipts
              (app_id,tenant_id,user_id,principal,intent_id,request_hash) VALUES (%s,%s,%s,%s,%s,%s)''',
              key+(digest,))
            return 'prepared'
    return 'ineligible'


def prepare(connection, identity, app, tenant, body):
    """Prepare a source-locked receipt; the coordinator owns the final decision."""
    _authorize(connection, identity, app, tenant)
    prefix, gid, digest = _identifiers(app, tenant, identity.principal, body)
    if _receipt(connection, identity, app, tenant, body, digest):
        return 'committed'
    prepared = _prepared(connection, prefix)
    if prepared:
        if prepared != [gid]:
            raise ConfirmationConflict()
        return 'prepared'
    try:
        connection.execute('BEGIN')
        connection.execute("SET LOCAL lock_timeout = '2s'")
        result = _admit(connection, identity, app, tenant, body, digest)
        if result != 'prepared':
            connection.execute('ROLLBACK')
            return result
        connection.execute(sql.SQL('PREPARE TRANSACTION {}').format(sql.Literal(gid)))
        return 'prepared'
    except BaseException:
        if connection.info.transaction_status != TransactionStatus.IDLE:
            connection.execute('ROLLBACK')
        raise


def finish(connection, identity, app, tenant, body, decision, *, guard_connection):
    """Apply a durable decision while a separate transaction holds the credential.

    PostgreSQL forbids COMMIT PREPARED inside a transaction, so the separate
    guarded connection serializes credential revocation with that command.
    """
    _, _, digest = _identifiers(app, tenant, identity.principal, body)
    return finish_digest(connection, identity, app, tenant, body['user'], body['intent_id'],
                         digest, decision, guard_connection=guard_connection)


def finish_digest(connection, identity, app, tenant, user, intent_id, digest, decision, *, guard_connection):
    """Resolve using a persisted digest, without retaining the source content."""
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise ValueError('invalid confirmation digest')
    body = {'user': user, 'intent_id': intent_id}
    if (guard_connection is connection or guard_connection.closed
            or guard_connection.info.transaction_status != TransactionStatus.IDLE):
        raise ValueError('participant requires a separate idle guard connection')
    with guard_connection.transaction():
        lock_current_identity(guard_connection,identity)
        if ('profile.confirm_evidence' not in identity.permissions or app != identity.app_id
                or tenant not in identity.tenants):
            raise ContactNotAuthorized()
        return _finish(connection,identity,app,tenant,body,digest,decision)


def _finish(connection, identity, app, tenant, body, digest, decision):
    if decision not in ('commit', 'abort'):
        raise ValueError('invalid decision')
    _authorize(connection, identity, app, tenant)
    prefix = _prefix(app, tenant, identity.principal, body)
    gid = prefix + digest.hex()
    prepared = _prepared(connection, prefix)
    if prepared:
        if prepared != [gid]:
            raise ConfirmationConflict()
        statement = 'COMMIT PREPARED {}' if decision == 'commit' else 'ROLLBACK PREPARED {}'
        deadline=time.monotonic()+2
        while True:
            try:
                connection.execute(sql.SQL(statement).format(sql.Literal(gid)))
                break
            except psycopg.errors.ObjectNotInPrerequisiteState:
                # A concurrent coordinator is resolving the same prepared
                # transaction. Wait boundedly; a timeout is not success.
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.02)
            except psycopg.errors.UndefinedObject:
                # Another worker completed it after our pg_prepared_xacts read.
                if decision == 'abort':
                    return _fence_abort(connection,identity,app,tenant,body,digest)
                if _abort_receipt(connection,identity,app,tenant,body,digest):
                    raise ConfirmationConflict() from None
                return 'committed' if _receipt(connection,identity,app,tenant,body,digest) else 'missing'
        if decision == 'abort':
            return _fence_abort(connection,identity,app,tenant,body,digest)
        return 'committed'
    if decision == 'abort':
        return _fence_abort(connection,identity,app,tenant,body,digest)
    if _abort_receipt(connection,identity,app,tenant,body,digest):
        raise ConfirmationConflict()
    if _receipt(connection, identity, app, tenant, body, digest):
        if decision == 'abort':
            raise ConfirmationConflict()
        return 'committed'
    return 'missing'
