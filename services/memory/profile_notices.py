"""Durable profile-change barriers; contents and owner data never enter Memory."""
import hashlib
import json

from psycopg.types.json import Jsonb

from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict


class NoticeConflict(Exception):
    pass


def invalidate(connection, identity, body, key, expected_scope=None):
    digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),
                                      ensure_ascii=False).encode()).digest()
    with connection.transaction():
        lock_current_identity(connection,identity)
        grants=connection.execute('''SELECT tenant_id FROM memory_profile_notifier_grants
          WHERE app_id=%s AND principal=%s AND user_id=%s AND tenant_id=ANY(%s)
          ORDER BY tenant_id LIMIT 2 FOR SHARE''',
          (identity.app_id,identity.principal,body['user'],sorted(identity.tenants))).fetchall()
        if len(grants)!=1:
            raise ContactNotAuthorized()
        scope=(identity.app_id,grants[0][0],body['user'])
        if expected_scope is not None and expected_scope != scope[:2]:
            raise ContactNotAuthorized()
        connection.execute('''INSERT INTO memory_subject_versions(app_id,tenant_id,user_id)
          VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''',scope)
        version=connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''',scope).fetchone()[0]
        connection.execute('''INSERT INTO memory_profile_notice_state(app_id,tenant_id,user_id)
          VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''',scope)
        highest,contiguous=connection.execute('''SELECT highest_seen,contiguous_version FROM memory_profile_notice_state
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''',scope).fetchone()
        connection.execute('''DELETE FROM memory_profile_notice_receipts
          WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s)
            AND created_at<clock_timestamp()-interval '24 hours' ''',scope+(identity.principal,key))
        receipt=connection.execute('''SELECT body_hash,response FROM memory_profile_notice_receipts
          WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s)''',
          scope+(identity.principal,key)).fetchone()
        if receipt:
            if bytes(receipt[0]) != digest:
                raise IdempotencyConflict()
            return receipt[1]
        previous=connection.execute('''SELECT event_id,profile_version FROM memory_profile_notice_events
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND (event_id=%s OR profile_version=%s)''',
          scope+(body['event_id'],body['profile_version'])).fetchall()
        if previous and previous != [(body['event_id'],body['profile_version'])]:
            raise NoticeConflict()
        if previous:
            state='duplicate'
        else:
            connection.execute('''INSERT INTO memory_profile_notice_events
              (app_id,tenant_id,user_id,event_id,profile_version) VALUES (%s,%s,%s,%s,%s)''',
              scope+(body['event_id'],body['profile_version']))
            state='applied'
            if body['profile_version'] > highest:
                highest=body['profile_version']
                version=connection.execute('''UPDATE memory_subject_versions SET version=version+1
                  WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''',scope).fetchone()[0]
            for (received,) in connection.execute('''SELECT profile_version FROM memory_profile_notice_events
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND profile_version>%s ORDER BY profile_version''',
              scope+(contiguous,)):
                if received != contiguous+1:
                    break
                contiguous=received
            connection.execute('''UPDATE memory_profile_notice_state SET highest_seen=%s,contiguous_version=%s
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''',(highest,contiguous)+scope)
        result={'event_id':body['event_id'],'state':state,'stamp_version':version}
        connection.execute('''INSERT INTO memory_profile_notice_receipts
          (app_id,tenant_id,user_id,principal,intention_key,body_hash,response) VALUES (%s,%s,%s,%s,%s,%s,%s)''',
          scope+(identity.principal,key,digest,Jsonb(result)))
        return result
