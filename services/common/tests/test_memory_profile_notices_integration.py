from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact
from services.memory.register_profile_notifier import register_notifier


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileNoticeIntegrationTest(unittest.TestCase):
    def test_out_of_order_duplicate_and_isolation(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in ('notice-a','notice-b'):
                for principal,permissions in [('backend',['session.open','memory.context']),
                                               ('profile',['profile.invalidate'])]:
                    token=app+'-'+principal
                    register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                        'tenants':['studio'],'credential':{'sha256':sha256(token.encode()).hexdigest(),
                        'principal':principal,'permissions':permissions,'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'pair','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
                register_notifier(db,{'app_id':app,'tenant':'studio','principal':'profile','user':'u'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(token,path,body,key=None):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+token} |
                               ({'Idempotency-Key':key} if key else {}))
        sessions={}; packets={}
        context={'purpose':'direct_answer','turn_id':'turn',
                 'budget':{'tokens':512,'encoding':'o200k_base'}}
        for app in ('notice-a','notice-b'):
            opened=post(app+'-backend','sessions',{'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(opened.status_code,200,opened.text)
            sessions[app]=opened.json()['session_id']
            packet=post(app+'-backend','sessions/'+sessions[app]+'/context',context)
            self.assertEqual(packet.status_code,200,packet.text)
            packets[app]=packet.json()['packet_id']
        def notice(app,event,version,key,user='u'):
            return post(app+'-profile','internal/profile-changes',
                {'event_id':event,'profile_version':version,'user':user},key)
        ahead=notice('notice-a','e2',2,'k2')
        self.assertEqual(ahead.status_code,200,ahead.text)
        self.assertEqual(ahead.json()['state'],'applied')
        self.assertEqual(notice('notice-a','e2',2,'k2').json(),ahead.json())
        self.assertEqual(notice('notice-a','e2',2,'another').json()['state'],'duplicate')
        self.assertEqual(notice('notice-a','e3',3,'k2').json()['code'],'idempotency_conflict')
        self.assertEqual(notice('notice-a','other',2,'conflict').json()['code'],'version_conflict')
        self.assertEqual(notice('notice-a','e3',3,'forbidden',user='other').status_code,403)
        self.assertEqual(post('notice-a-backend','internal/profile-changes',
            {'event_id':'e3','profile_version':3,'user':'u'},'bad').status_code,403)
        with psycopg.connect(dsn) as db:
            state=db.execute('''SELECT highest_seen,contiguous_version FROM memory_profile_notice_state
              WHERE app_id='notice-a' AND tenant_id='studio' AND user_id='u' ''').fetchone()
            self.assertEqual(state,(2,0))
        old=post('notice-a-backend','sessions/'+sessions['notice-a']+'/context',
                 context | {'anchor_packet_id':packets['notice-a']})
        self.assertEqual((old.status_code,old.json()['code']),(409,'stale_context'))
        other=post('notice-b-backend','sessions/'+sessions['notice-b']+'/context',
                   context | {'anchor_packet_id':packets['notice-b']})
        self.assertEqual(other.status_code,200,other.text)
        late=notice('notice-a','e1',1,'k1')
        self.assertEqual(late.status_code,200,late.text)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('''SELECT highest_seen,contiguous_version FROM memory_profile_notice_state
              WHERE app_id='notice-a' AND tenant_id='studio' AND user_id='u' ''').fetchone(),(2,2))
            self.assertIsNone(db.execute("SELECT 1 FROM memory_profile_notice_state WHERE app_id='notice-b'").fetchone())
            db.execute('''UPDATE memory_profile_notice_receipts SET created_at=clock_timestamp()-interval '25 hours'
              WHERE app_id='notice-a' AND intention_key='k2' ''')
        self.assertEqual(notice('notice-a','e3',3,'k2').json()['state'],'applied')
