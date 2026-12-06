"""Deliver Memory proof invalidations with application-scoped credentials."""
import logging
import os
import signal
import time
from uuid import uuid4

import requests
from psycopg.types.json import Jsonb
from services.user_profile.notice_worker import read_routes


def send_notice(root, token, body, key, app, tenant):
    response = requests.post(root.rstrip('/') + '/v1/internal/source-changes', json=body,
        headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key,
                 'X-Expected-App': app, 'X-Expected-Tenant': tenant},
        timeout=(5, 20), allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError('invalid notification status')
    reply = response.json()
    if (not isinstance(reply, dict) or set(reply) != {'event_id', 'state', 'profile_version'}
            or reply['event_id'] != body['event_id'] or reply['state'] not in ('applied', 'duplicate')
            or type(reply['profile_version']) is not int or reply['profile_version'] < 0):
        raise ValueError('invalid notification acknowledgement')


def run_once(connection, routes, root, send=send_notice):
    if not connection.autocommit:
        raise ValueError('notifier requires autocommit')
    if not routes:
        return False
    pairs = [{'app_id': app, 'tenant_id': tenant} for app, tenant in routes]
    with connection.transaction():
        row = connection.execute('''SELECT n.event_id,n.app_id,n.tenant_id,n.user_id,n.dependency_id,
          n.source_revision,n.source_epoch,n.action FROM memory_profile_source_notices n
          JOIN jsonb_to_recordset(%s::jsonb) AS route(app_id text,tenant_id text)
            ON (route.app_id,route.tenant_id)=(n.app_id,n.tenant_id)
          WHERE n.delivered_at IS NULL AND n.next_attempt<=clock_timestamp()
            AND (n.lease_until IS NULL OR n.lease_until<clock_timestamp())
          ORDER BY n.next_attempt,n.created_at,n.event_id FOR UPDATE OF n SKIP LOCKED LIMIT 1''',
          (Jsonb(pairs),)).fetchone()
        if not row:
            return False
        event, app, tenant, user, dependency, revision, epoch, action = row
        lease = uuid4()
        connection.execute('''UPDATE memory_profile_source_notices SET lease_id=%s,
          lease_until=clock_timestamp()+interval '90 seconds',attempts=attempts+1 WHERE event_id=%s''',
          (lease, event))
    body = {'event_id': event, 'user': user, 'source_id': dependency, 'source_revision': revision,
            'source_epoch': epoch, 'action': action}
    try:
        send(root, routes[(app, tenant)], body, event, app, tenant)
    except Exception:
        with connection.transaction():
            connection.execute('''UPDATE memory_profile_source_notices SET lease_id=NULL,lease_until=NULL,
              next_attempt=clock_timestamp()+interval '10 seconds'
              WHERE event_id=%s AND lease_id=%s AND delivered_at IS NULL''', (event, lease))
        return True
    with connection.transaction():
        connection.execute('''UPDATE memory_profile_source_notices SET delivered_at=clock_timestamp(),
          lease_id=NULL,lease_until=NULL WHERE event_id=%s AND lease_id=%s AND delivered_at IS NULL''',
          (event, lease))
    return True


def main():
    import psycopg
    from services.common.migrate import verify_migrations
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False
    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    root = os.environ['USER_PROFILE_API_URL']
    path = os.environ['MEMORY_PROFILE_ROUTES_FILE']
    while not stopping:
        try:
            with psycopg.connect(os.environ.get('DATABASE_URL', ''), autocommit=True, connect_timeout=5) as connection:
                verify_migrations(connection, 'memory')
                while not stopping:
                    if not run_once(connection, read_routes(path), root):
                        time.sleep(1)
        except (psycopg.Error, OSError, ValueError):
            logging.error('Memory profile notice worker unavailable; retrying')
            if not stopping:
                time.sleep(5)


if __name__ == '__main__':
    main()
