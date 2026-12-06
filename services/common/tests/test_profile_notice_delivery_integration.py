from hashlib import sha256
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_profile_notifier import register_notifier
from services.user_profile.notice_worker import run_once
from services.user_profile.request_gate import try_exclusive


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileNoticeDeliveryTest(unittest.TestCase):
    def test_lost_ack_expired_lease_and_app_isolation(self):
        import psycopg
        port=os.environ['TEST_PG_PORT']
        memory_dsn=f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        profile_dsn=f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        for dsn,service in ((memory_dsn,'memory'),(profile_dsn,'user-profile')):
            with psycopg.connect(dsn) as db:
                migrate(db,service)
                for app in ('notice-delivery-a','notice-delivery-b'):
                    principal='notifier' if service=='memory' else 'backend'
                    token=app+'-'+principal
                    register(db,{'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                        'credential':{'sha256':sha256(token.encode()).hexdigest(),'principal':principal,
                        'permissions':['profile.invalidate' if service=='memory' else 'profile.write'],
                        'tenants':['studio']}})
                    if service=='memory':
                        register_notifier(db,{'app_id':app,'tenant':'studio','principal':principal,'user':'u7'})
                    else:
                        register_subject(db,{'app_id':app,'tenant':'studio','principal':principal,'user':'u7'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':memory_dsn}):
            memory=TestClient(create_app())
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':profile_dsn}):
            profile=TestClient(create_app())
        for app,value in (('notice-delivery-a','альт'),('notice-delivery-b','скрипка')):
            response=profile.post('/v1/users/u7/claims',headers={'Authorization':'Bearer '+app+'-backend',
                'Idempotency-Key':'same'},json={'expected_profile_version':0,'input':{
                'fact':{'field':'music.instrument','kind':'stated_fact','value':value},
                'basis':{'type':'setting','form_id':'same'}}})
            self.assertEqual(response.status_code,201,response.text)
        events=[]
        def accepted(root,token,body,key,app,tenant):
            response=memory.post('/v1/internal/profile-changes',json=body,
                headers={'Authorization':'Bearer '+token,'Idempotency-Key':key,
                         'X-Expected-App':app,'X-Expected-Tenant':tenant})
            self.assertEqual(response.status_code,200,response.text)
            events.append((token,body['event_id'],response.json()))
        def lost(root,token,body,key,app,tenant):
            accepted(root,token,body,key,app,tenant)
            raise TimeoutError('response lost after remote commit')
        routes_a={('notice-delivery-a','studio'):'notice-delivery-a-notifier'}
        routes_b={('notice-delivery-b','studio'):'notice-delivery-b-notifier'}
        with psycopg.connect(profile_dsn,autocommit=True) as db:
            with psycopg.connect(profile_dsn,autocommit=True) as cutover:
                self.assertTrue(try_exclusive(cutover, 'notice-delivery-a'))
                def gated_delivery(root,token,body,key,app,tenant):
                    self.assertEqual(app, 'notice-delivery-b')
                    with psycopg.connect(profile_dsn,autocommit=True) as concurrent:
                        self.assertFalse(try_exclusive(concurrent, app))
                    raise TimeoutError('retry deliberately')
                self.assertTrue(run_once(db,routes_a | routes_b,'unused',gated_delivery))
                self.assertEqual(db.execute("SELECT attempts FROM user_profile_outbox WHERE app_id='notice-delivery-a'").fetchone()[0],0)
            db.execute("UPDATE user_profile_outbox SET next_attempt=clock_timestamp() WHERE app_id='notice-delivery-b'")
            wrong_routes={('notice-delivery-a','studio'):'notice-delivery-b-notifier'}
            self.assertTrue(run_once(db,wrong_routes,'unused',accepted))
            row=db.execute("SELECT event_id,delivered_at FROM user_profile_outbox WHERE app_id='notice-delivery-a'").fetchone()
            self.assertIsNone(row[1])
            with psycopg.connect(memory_dsn) as remote:
                self.assertEqual(remote.execute("SELECT count(*) FROM memory_profile_notice_events WHERE app_id LIKE 'notice-delivery-%'").fetchone()[0],0)
            db.execute('UPDATE user_profile_outbox SET next_attempt=clock_timestamp() WHERE event_id=%s',(row[0],))
            self.assertTrue(run_once(db,routes_a,'unused',lost))
            row=db.execute("SELECT event_id,delivered_at,attempts FROM user_profile_outbox WHERE app_id='notice-delivery-a'").fetchone()
            self.assertIsNone(row[1]); self.assertEqual(row[2],2)
            db.execute('UPDATE user_profile_outbox SET next_attempt=clock_timestamp() WHERE event_id=%s',(row[0],))
            self.assertTrue(run_once(db,routes_a,'unused',accepted))
            row=db.execute('SELECT delivered_at,attempts FROM user_profile_outbox WHERE event_id=%s',(row[0],)).fetchone()
            self.assertIsNotNone(row[0]); self.assertEqual(row[1],3)
            self.assertEqual(events[0][1:],events[1][1:])
            self.assertIsNone(db.execute("SELECT delivered_at FROM user_profile_outbox WHERE app_id='notice-delivery-b'").fetchone()[0])
            def stale_ack(root,token,body,key,app,tenant):
                accepted(root,token,body,key,app,tenant)
                with psycopg.connect(profile_dsn) as other:
                    other.execute('UPDATE user_profile_outbox SET lease_id=%s WHERE event_id=%s',(uuid4(),body['event_id']))
            self.assertTrue(run_once(db,routes_b,'unused',stale_ack))
            row=db.execute("SELECT event_id,delivered_at FROM user_profile_outbox WHERE app_id='notice-delivery-b'").fetchone()
            self.assertIsNone(row[1])
            db.execute("UPDATE user_profile_outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE event_id=%s",(row[0],))
            self.assertTrue(run_once(db,routes_b,'unused',accepted))
            self.assertIsNotNone(db.execute('SELECT delivered_at FROM user_profile_outbox WHERE event_id=%s',(row[0],)).fetchone()[0])
        with psycopg.connect(memory_dsn) as db:
            rows=db.execute("SELECT app_id,count(*) FROM memory_profile_notice_events WHERE app_id LIKE 'notice-delivery-%' GROUP BY app_id ORDER BY app_id").fetchall()
            self.assertEqual(rows,[('notice-delivery-a',1),('notice-delivery-b',1)])
