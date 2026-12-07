"""Recover durable confirmation decisions without retaining their content."""
import logging
import os
import signal
import time

from psycopg.types.json import Jsonb

from services.user_profile.confirmation_journal import coordinator_guard, decide, resolved
from services.user_profile.request_gate import shared


def _due(connection, pairs):
    """Scan in bounded pages, even if many earlier coordinators are live."""
    after = None
    while True:
        rows = connection.execute('''SELECT d.app_id,d.tenant_id,d.user_id,d.principal,d.intention_key,
            d.intent_id,d.evidence_hash,d.next_attempt,d.created_at
          FROM user_profile_confirmation_decisions d
          JOIN jsonb_to_recordset(%s::jsonb) route(app_id text,tenant_id text)
            ON (route.app_id,route.tenant_id)=(d.app_id,d.tenant_id)
          WHERE d.resolved_at IS NULL AND d.next_attempt<=clock_timestamp()
            AND (%s::timestamptz IS NULL OR
                 (d.next_attempt,d.created_at,d.app_id,d.tenant_id,d.user_id,d.principal,d.intention_key)>
                 (%s::timestamptz,%s::timestamptz,%s,%s,%s,%s,%s))
          ORDER BY d.next_attempt,d.created_at,d.app_id,d.tenant_id,d.user_id,d.principal,d.intention_key
          LIMIT 64''', (Jsonb(pairs),) + ((None,)*8 if after is None else (after[0],)+after)).fetchall()
        if not rows:
            return
        for row in rows:
            app,tenant,user,principal,key,intent,digest,next_attempt,created_at = row
            after = (next_attempt,created_at,app,tenant,user,principal,key)
            yield app,tenant,user,principal,key,intent,digest
        if len(rows) < 64:
            return


def run_once(connection, routes, send):
    """Resolve one abandoned intent; ``send`` must authenticate the selected route.

    A live coordinator holds the same session guard. Its pending operation is
    skipped, not cancelled. After process death pending is durably aborted;
    commit is retried until Memory explicitly confirms it. No claim or source
    content is needed for recovery.
    """
    if not connection.autocommit:
        raise ValueError('recovery requires autocommit')
    if not routes:
        return False
    pairs = [{'app_id': app, 'tenant_id': tenant} for app, tenant in routes]
    for app, tenant, user, principal, key, intent, evidence_hash in _due(connection, pairs):
        with shared(connection, app) as acquired_gate:
            if not acquired_gate:
                continue
            scope = (app, tenant, user)
            with coordinator_guard(connection, scope, principal, key, wait=False) as acquired:
                if not acquired:
                    continue
                with connection.transaction():
                    row = connection.execute('''SELECT decision,resolved_at FROM user_profile_confirmation_decisions
                      WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) FOR UPDATE''',
                      scope + (principal, key)).fetchone()
                    if not row or row[1] is not None:
                        continue
                    decision = row[0]
                    if decision == 'pending':
                        decision = 'abort'
                        decide(connection, scope, principal, key, decision)
                    connection.execute('''UPDATE user_profile_confirmation_decisions SET attempts=attempts+1,
                      next_attempt=clock_timestamp()+interval '10 seconds'
                      WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s)''',
                      scope + (principal, key))
                try:
                    result = send(routes[(app, tenant)], app, tenant, user, intent, bytes(evidence_hash), decision)
                except Exception:
                    # Uncertain result is never interpreted as successful recovery.
                    return True
                if result == ('committed' if decision == 'commit' else 'aborted'):
                    with connection.transaction():
                        resolved(connection, scope, principal, key, decision)
                return True
    return False


def main():
    from services.user_profile.authority_config import authority_enforced
    enforced = authority_enforced()
    import psycopg
    from services.common.migrate import verify_migrations
    from services.user_profile.confirmation_transport import resolve
    from services.user_profile.notice_worker import read_routes
    from services.user_profile.storage_routes import load_storage_routes
    from services.user_profile.worker_authority import check_storage, groups as owner_groups, worker_lease

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    root = os.environ['MEMORY_API_URL']
    path = os.environ['PROFILE_MEMORY_ROUTES_FILE']

    def send(token, app, tenant, user, intent, digest, decision):
        return resolve(root, token, app, tenant, user, intent, digest, decision)

    while not stopping:
        try:
            snapshot = load_storage_routes(os.environ.get('DATABASE_URL', ''), os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
            groups = owner_groups(snapshot, read_routes(path), enforced,
                                  os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))
        except (OSError, ValueError):
            # Routes contain credentials: never log file contents or errors.
            logging.error('Profile confirmation recovery unavailable; retrying')
            time.sleep(5)
            continue
        did_work = False
        for dsn, routes, app, owner in groups:
            if stopping:
                break
            try:
                with worker_lease(os.environ.get('DATABASE_URL', ''), app, owner) as storage_id:
                    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
                        verify_migrations(connection, 'user-profile')
                        check_storage(connection, storage_id)
                        did_work = run_once(connection, routes, send) or did_work
            except (psycopg.Error, OSError, ValueError):
                logging.error('Profile confirmation owner unavailable; retrying')
        if not did_work and not stopping:
            time.sleep(1)


if __name__ == '__main__':
    main()
