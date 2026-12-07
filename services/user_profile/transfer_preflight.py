"""Check two closed Profile owners while their cooperative gates are locked.

This is diagnostic only. Independent PostgreSQL locks do not establish a
durable, unique cross-database owner if a session is lost; no gate is opened
and the result must not be treated as permission to switch routes.
"""
from contextlib import contextmanager
from psycopg.pq import TransactionStatus

from services.user_profile.cutover_audit import audit
from services.user_profile.request_gate import try_exclusive
from services.user_profile.transfer_compare import compare
from services.user_profile.transfer_copy import _endpoint, _storage_identity


@contextmanager
def guarded_preflight(source_guard, destination_guard, source, destination, app_id):
    connections = (source_guard, destination_guard, source, destination)
    if len({id(item) for item in connections}) != 4:
        raise ValueError('four independent connections are required')
    if not source_guard.autocommit or not destination_guard.autocommit:
        raise ValueError('gate connections require autocommit')
    if any(db.info.transaction_status != TransactionStatus.IDLE for db in connections):
        raise ValueError('preflight requires idle connections')
    endpoints = [_endpoint(db) for db in connections]
    identities = [_storage_identity(db) for db in connections]
    source.commit()
    destination.commit()
    if (endpoints[0] != endpoints[2] or endpoints[1] != endpoints[3]
            or endpoints[0] == endpoints[1] or None in endpoints[0][:2] or None in endpoints[1][:2]
            or identities[0] != identities[2] or identities[1] != identities[3]
            or identities[0] == identities[1]):
        raise ValueError('preflight connections have incompatible owners')
    acquired = []
    try:
        for guard in (source_guard, destination_guard):
            if not try_exclusive(guard, app_id):
                raise ValueError('profile owner is busy')
            acquired.append(guard)
        gates = [guard.execute('SELECT closed,epoch FROM user_profile_transfer_gates WHERE app_id=%s',
                               (app_id,)).fetchone() for guard in (source_guard, destination_guard)]
        if any(not row or not row[0] for row in gates):
            raise ValueError('both profile owners must be closed')
        audits = [audit(db, app_id) for db in (source, destination)]
        if any(any(value for key, value in result.items() if key != 'authorizes_cutover') for result in audits):
            raise ValueError('profile owner has unresolved work')
        result = compare(source, destination, app_id)
        if not result['portable_revisions_identical'] or any(
                not value['identical'] for table, value in result['tables'].items()
                if table not in ('user_profile_claim_revisions', 'user_profile_commit_ledger')):
            raise ValueError('profile owner snapshots differ')
        yield {'snapshots_match': True, 'source_epoch': gates[0][1],
               'destination_epoch': gates[1][1], 'authorizes_cutover': False}
    finally:
        for guard in reversed(acquired):
            try:
                guard.execute('SELECT pg_advisory_unlock(hashtextextended(%s, 0))',
                              ('companion:user-profile:request:' + app_id,))
            except Exception:
                guard.close()


def preflight(source_guard, destination_guard, source, destination, app_id):
    with guarded_preflight(source_guard, destination_guard, source, destination, app_id) as result:
        return result
