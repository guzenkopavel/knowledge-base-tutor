"""Deliver profile version barriers using per-application credentials and durable leases."""
import json
import logging
import os
from pathlib import Path
import signal
import time
from uuid import uuid4

import requests
from psycopg.types.json import Jsonb

from services.user_profile.request_gate import try_shared, release_shared


def read_routes(path):
    """The secret file maps app_id -> tenant_id -> Memory bearer token."""
    value=json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(value,dict):
        raise ValueError('invalid notification routes')
    routes={}
    for app,tenants in value.items():
        if not isinstance(app,str) or not isinstance(tenants,dict):
            continue
        for tenant,token in tenants.items():
            if (not isinstance(tenant,str) or not isinstance(token,str) or not token
                    or len(token)>4096 or any(c in token for c in '\r\n')):
                continue
            routes[(app,tenant)]=token
    return routes


def send_notice(root,token,body,key,app,tenant):
    response=requests.post(root.rstrip('/')+'/v1/internal/profile-changes',json=body,
        headers={'Authorization':'Bearer '+token,'Idempotency-Key':key,
                 'X-Expected-App':app,'X-Expected-Tenant':tenant},timeout=(5,20),allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError('invalid notification status')
    reply=response.json()
    if (not isinstance(reply,dict) or set(reply)!={'event_id','state','stamp_version'}
            or reply['event_id'] != body['event_id'] or reply['state'] not in ('applied','duplicate')
            or type(reply['stamp_version']) is not int or reply['stamp_version']<0):
        raise ValueError('invalid notification acknowledgement')


def run_once(connection,routes,root,send=send_notice):
    """Perform one HTTP attempt outside locks; a stale lease cannot acknowledge it."""
    if not connection.autocommit:
        raise ValueError('notifier requires autocommit')
    if not routes:
        return False
    pairs=[{'app_id':app,'tenant_id':tenant} for app,tenant in routes]
    excluded=[]
    while True:
        acquired = False
        try:
            with connection.transaction():
                row=connection.execute('''SELECT o.event_id,o.app_id,o.tenant_id,o.user_id,o.profile_version
                  FROM user_profile_outbox o JOIN jsonb_to_recordset(%s::jsonb) AS route(app_id text,tenant_id text)
                    ON (route.app_id,route.tenant_id)=(o.app_id,o.tenant_id)
                  WHERE o.delivered_at IS NULL AND o.next_attempt<=clock_timestamp()
                    AND (o.lease_until IS NULL OR o.lease_until<clock_timestamp())
                    AND NOT (o.app_id=ANY(%s::text[]))
                  ORDER BY o.next_attempt,o.created_at,o.event_id FOR UPDATE OF o SKIP LOCKED LIMIT 1''',
                  (Jsonb(pairs),excluded)).fetchone()
                if not row:
                    return False
                event,app,tenant,user,version=row
                if not try_shared(connection,app):
                    excluded.append(app)
                    continue
                acquired = True
                lease=uuid4()
                connection.execute('''UPDATE user_profile_outbox SET lease_id=%s,
                      lease_until=clock_timestamp()+interval '90 seconds',attempts=attempts+1 WHERE event_id=%s''',
                  (lease,event))
        except BaseException:
            if acquired:
                release_shared(connection, app)
            raise
        break
    try:
        body={'event_id':event,'user':user,'profile_version':version}
        try:
            send(root,routes[(app,tenant)],body,event,app,tenant)
        except Exception:
            with connection.transaction():
                connection.execute('''UPDATE user_profile_outbox SET lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '10 seconds'
                  WHERE event_id=%s AND lease_id=%s AND delivered_at IS NULL''',(event,lease))
            return True
        with connection.transaction():
            connection.execute('''UPDATE user_profile_outbox SET delivered_at=clock_timestamp(),lease_id=NULL,lease_until=NULL
              WHERE event_id=%s AND lease_id=%s AND delivered_at IS NULL''',(event,lease))
        return True
    finally:
        release_shared(connection,app)


def main():
    from services.user_profile.authority_config import authority_enforced
    enforced = authority_enforced()
    import psycopg
    from services.common.migrate import verify_migrations
    from services.user_profile.storage_routes import load_storage_routes
    from services.user_profile.worker_authority import check_storage, groups as owner_groups, worker_lease

    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    stopping=False
    def stop(_signal,_frame):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    root=os.environ['MEMORY_API_URL']
    path=os.environ['PROFILE_MEMORY_ROUTES_FILE']
    while not stopping:
        try:
            snapshot=load_storage_routes(os.environ.get('DATABASE_URL',''),os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
            groups=owner_groups(snapshot,read_routes(path),enforced,
                                os.environ.get('PROFILE_DEFAULT_OWNER_ID','default'))
        except (OSError,ValueError):
            # The file contains credentials; never log file contents or exceptions.
            logging.error('Profile notice worker unavailable; retrying')
            time.sleep(5)
            continue
        did_work=False
        for dsn,routes,app,owner in groups:
            if stopping:
                break
            try:
                with worker_lease(os.environ.get('DATABASE_URL',''),app,owner) as storage_id:
                    with psycopg.connect(dsn,autocommit=True,connect_timeout=5) as connection:
                        verify_migrations(connection,'user-profile')
                        check_storage(connection,storage_id)
                        did_work=run_once(connection,routes,root) or did_work
            except (psycopg.Error,OSError,ValueError):
                logging.error('Profile notice owner unavailable; retrying')
        if not did_work and not stopping:
            time.sleep(1)


if __name__=='__main__':
    main()
