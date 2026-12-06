"""Coordinator exercised against two databases and an actual Memory HTTP server."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Barrier, Event, Thread
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import psycopg
import uvicorn

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.profile_evidence import issue
from services.memory.register_contact import register_contact
from services.user_profile.confirmation_coordinator import confirm
from services.user_profile.memory_evidence_client import EvidenceUnavailable
from services.user_profile.publish_dictionary import publish_dictionary


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ConfirmationCoordinatorTest(unittest.TestCase):
    def test_confirmation_retry_and_uncertain_prepare(self):
        port=os.environ['TEST_PG_PORT']
        md=f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd=f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app='coordinator-network'
        credential={'sha256':hashlib.sha256(app.encode()).hexdigest(), 'principal':'backend','tenants':['studio']}
        with psycopg.connect(md) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_evidence':{'enabled':True}},
                'credential':credential | {'permissions':['session.open','event.write','profile.evidence','profile.confirm_evidence']}})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with psycopg.connect(pd) as db:
            migrate(db,'user-profile')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
                'credential':credential | {'permissions':['profile.write','profile.manage','profile.confirm','profile.erase']}})
            register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
            fields=db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current',(app,)).fetchone()[0]
            fields=[entry | {'accept_hypothesis':True} if entry['field']=='human.goal' else entry for entry in fields]
            publish_dictionary(db,{'app_id':app,'expected_revision':1,'fields':fields})
        identity=PostgresCredentialRegistry(lambda:psycopg.connect(pd)).authenticate('Bearer '+app)
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':md}):
            memory=create_app()
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':pd}):
            profile=TestClient(create_app())
        ms=TestClient(memory); headers={'Authorization':'Bearer '+app}
        opened=ms.post('/v1/sessions',headers=headers | {'Idempotency-Key':'open'},json={'client_session':'c',
            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}}).json()
        sock=socket.socket(); sock.bind(('127.0.0.1',0)); sock.listen(10)
        server=uvicorn.Server(uvicorn.Config(memory,log_level='error'))
        thread=Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True); thread.start()
        try:
            for _ in range(100):
                if server.started: break
                time.sleep(.02)
            self.assertTrue(server.started)
            with tempfile.TemporaryDirectory() as tmp:
                routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({app:{'studio':app}}))
                with patch.dict(os.environ,{'MEMORY_API_URL':f'http://127.0.0.1:{sock.getsockname()[1]}',
                                            'PROFILE_MEMORY_ROUTES_FILE':str(routes)}):
                    def candidate(number,version):
                        source=ms.post('/v1/sessions/'+opened['session_id']+'/events',
                          headers=headers | {'Idempotency-Key':f'e{number}'},json={'write_ref':opened['write_ref'],
                          'policy_epoch':opened['stamp']['policy_epoch'],'branch_rev':opened['stamp']['branch_rev'],
                          'event':{'meta':{'event_id':f'e{number}','turn_id':f't{number}','source_id':f's{number}',
                          'source_rev':1,'role':'user','speaker':'u','origin':'conversation',
                          'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                          'data':{'kind':'message','stage':'final_input','text':'Моя цель'}}})
                        self.assertEqual(source.status_code,200,source.text)
                        fact={'field':'human.goal','value':f'цель {number}','kind':'hypothesis'}
                        with psycopg.connect(md) as db:
                            proof=issue(db,app,'studio','u',source.json()['source']['id'],1,fact,{})['proof']
                        reply=profile.post('/v1/users/u/claims',headers=headers | {'Idempotency-Key':f'claim{number}'},
                          json={'expected_profile_version':version,'input':{'fact':fact,'basis':{'type':'memory','proofs':[proof]}}})
                        self.assertEqual(reply.status_code,201,reply.text)
                        return reply.json()['claim_id'],source.json()['source']['id']
                    first,_=candidate(1,0)
                    command={'action':'confirm','expected_profile_version':1,'expected_revision':1}
                    path='/v1/users/u/claims/'+first+'/changes'
                    barrier=Barrier(2)
                    def simultaneous():
                        barrier.wait(timeout=5)
                        return profile.post(path,headers=headers | {'Idempotency-Key':'confirm1'},json=command)
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        requests=[pool.submit(simultaneous) for _ in range(2)]
                        replies=[future.result(timeout=20) for future in requests]
                    for response in replies:
                        self.assertEqual(response.status_code,200,response.text)
                    result=replies[0].json()
                    self.assertEqual(replies[1].json(),result)
                    self.assertEqual((result['profile_version'],result['state']),(2,'active'))
                    repeated=profile.post(path,headers=headers | {'Idempotency-Key':'confirm1'},json=command)
                    self.assertEqual(repeated.status_code,200,repeated.text)
                    self.assertEqual(repeated.json(),result)
                    second,_=candidate(2,2)
                    from services.user_profile import confirmation_coordinator as coordinator
                    original=coordinator.prepare
                    def lose_response(*args,**kwargs):
                        self.assertEqual(original(*args,**kwargs),'prepared')
                        raise EvidenceUnavailable()
                    with patch.object(coordinator,'prepare',side_effect=lose_response):
                        with self.assertRaises(EvidenceUnavailable):
                            confirm(lambda:psycopg.connect(pd),identity,'u',second,
                                    {'action':'confirm','expected_profile_version':3,'expected_revision':1},'confirm2',None)
                    with psycopg.connect(pd) as db:
                        self.assertEqual(db.execute('SELECT profile_version FROM user_profile_state WHERE app_id=%s',(app,)).fetchone()[0],3)
                        self.assertEqual(db.execute('''SELECT decision FROM user_profile_confirmation_decisions
                          WHERE app_id=%s ORDER BY created_at DESC LIMIT 1''',(app,)).fetchone()[0],'abort')
                    from services.user_profile.confirmation_recovery import run_once
                    from services.user_profile.confirmation_transport import resolve
                    root=f'http://127.0.0.1:{sock.getsockname()[1]}'
                    with psycopg.connect(pd,autocommit=True) as db:
                        self.assertTrue(run_once(db,{(app,'studio'):app},
                            lambda token, a, t, u, i, d, decision: resolve(root,token,a,t,u,i,d,decision)))
                    third,_=candidate(3,3)
                    third_path='/v1/users/u/claims/'+third+'/changes'
                    third_command={'action':'confirm','expected_profile_version':4,'expected_revision':1}
                    original_resolve=coordinator.resolve
                    def lose_commit_reply(*args,**kwargs):
                        self.assertEqual(original_resolve(*args,**kwargs),'committed')
                        raise EvidenceUnavailable()
                    with patch.object(coordinator,'resolve',side_effect=lose_commit_reply):
                        lost=profile.post(third_path,headers=headers | {'Idempotency-Key':'confirm3'},json=third_command)
                        self.assertEqual(lost.status_code,503,lost.text)
                    retried=profile.post(third_path,headers=headers | {'Idempotency-Key':'confirm3'},json=third_command)
                    self.assertEqual(retried.status_code,200,retried.text)
                    self.assertEqual(retried.json()['profile_version'],5)
                    fourth,fourth_source=candidate(4,5)
                    ready,release=Event(),Event()
                    def pause_after_prepare(*args,**kwargs):
                        outcome=original(*args,**kwargs)
                        ready.set()
                        if not release.wait(10):
                            raise TimeoutError('test did not release confirmation')
                        return outcome
                    def confirm_fourth():
                        return confirm(lambda:psycopg.connect(pd),identity,'u',fourth,
                                       {'action':'confirm','expected_profile_version':6,'expected_revision':1},'confirm4',None)
                    def revoke_source():
                        with psycopg.connect(md) as db:
                            db.execute("SET LOCAL lock_timeout='250ms'")
                            db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                       (fourth_source,))
                    with patch.object(coordinator,'prepare',side_effect=pause_after_prepare), ThreadPoolExecutor(max_workers=2) as pool:
                        future=pool.submit(confirm_fourth)
                        self.assertTrue(ready.wait(10))
                        try:
                            with self.assertRaises(psycopg.errors.LockNotAvailable):
                                pool.submit(revoke_source).result(timeout=5)
                        finally:
                            release.set()
                        self.assertEqual(future.result(timeout=10)['profile_version'],7)
                    revoke_source()
                    fifth,fifth_source=candidate(5,7)
                    with psycopg.connect(md) as db:
                        db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                   (fifth_source,))
                    from services.user_profile.claims import UnsupportedEvidence
                    with self.assertRaises(UnsupportedEvidence):
                        confirm(lambda:psycopg.connect(pd),identity,'u',fifth,
                                {'action':'confirm','expected_profile_version':8,'expected_revision':1},'confirm5',None)
                    with psycopg.connect(pd,autocommit=True) as db:
                        self.assertTrue(run_once(db,{(app,'studio'):app},
                            lambda token, a, t, u, i, d, decision: resolve(root,token,a,t,u,i,d,decision)))
                        self.assertEqual(db.execute('SELECT profile_version FROM user_profile_state WHERE app_id=%s',(app,)).fetchone()[0],8)
                    sixth,_=candidate(6,8)
                    marker=Path(tmp)/'prepared.marker'
                    child_source='''
import os, time
from unittest.mock import patch
import psycopg
from services.common.identity import PostgresCredentialRegistry
from services.user_profile import confirmation_coordinator as coordinator
dsn=os.environ['TEST_PROFILE_DSN']
identity=PostgresCredentialRegistry(lambda:psycopg.connect(dsn)).authenticate('Bearer coordinator-network')
original=coordinator.prepare
def pause(*args,**kwargs):
    assert original(*args,**kwargs)=='prepared'
    open(os.environ['TEST_MARKER'],'w').close()
    time.sleep(60)
with patch.object(coordinator,'prepare',side_effect=pause):
    coordinator.confirm(lambda:psycopg.connect(dsn),identity,'u',os.environ['TEST_CLAIM'],
        {'action':'confirm','expected_profile_version':9,'expected_revision':1},'crashed',None)
'''
                    env=os.environ.copy() | {'TEST_PROFILE_DSN':pd,'TEST_MARKER':str(marker),'TEST_CLAIM':sixth}
                    child=subprocess.Popen([sys.executable,'-c',child_source],env=env,
                                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    try:
                        deadline=time.monotonic()+15
                        while not marker.exists() and child.poll() is None and time.monotonic()<deadline:
                            time.sleep(.05)
                        self.assertTrue(marker.exists(),'child did not prepare before exit or timeout')
                    finally:
                        child.kill(); child.wait(timeout=5)
                    with psycopg.connect(pd,autocommit=True) as db:
                        self.assertTrue(run_once(db,{(app,'studio'):app},
                            lambda token, a, t, u, i, d, decision: resolve(root,token,a,t,u,i,d,decision)))
                        self.assertEqual(db.execute('SELECT profile_version FROM user_profile_state WHERE app_id=%s',(app,)).fetchone()[0],9)
                    seventh,_=candidate(7,9)
                    commit_marker=Path(tmp)/'committed.marker'
                    commit_source='''
import os, time
from unittest.mock import patch
import psycopg
from services.common.identity import PostgresCredentialRegistry
from services.user_profile import confirmation_coordinator as coordinator
dsn=os.environ['TEST_PROFILE_DSN']
identity=PostgresCredentialRegistry(lambda:psycopg.connect(dsn)).authenticate('Bearer coordinator-network')
def pause(*args,**kwargs):
    open(os.environ['TEST_MARKER'],'w').close()
    time.sleep(60)
with patch.object(coordinator,'resolve',side_effect=pause):
    coordinator.confirm(lambda:psycopg.connect(dsn),identity,'u',os.environ['TEST_CLAIM'],
        {'action':'confirm','expected_profile_version':10,'expected_revision':1},'crashed-commit',None)
'''
                    env=os.environ.copy() | {'TEST_PROFILE_DSN':pd,'TEST_MARKER':str(commit_marker),'TEST_CLAIM':seventh}
                    child=subprocess.Popen([sys.executable,'-c',commit_source],env=env,
                                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    try:
                        deadline=time.monotonic()+15
                        while not commit_marker.exists() and child.poll() is None and time.monotonic()<deadline:
                            time.sleep(.05)
                        self.assertTrue(commit_marker.exists(),'child did not commit Profile before exit or timeout')
                    finally:
                        child.kill(); child.wait(timeout=5)
                    with psycopg.connect(pd,autocommit=True) as db:
                        self.assertEqual(db.execute('''SELECT decision,resolved_at FROM user_profile_confirmation_decisions
                          WHERE app_id=%s ORDER BY created_at DESC LIMIT 1''',(app,)).fetchone(),('commit',None))
                        self.assertTrue(run_once(db,{(app,'studio'):app},
                            lambda token, a, t, u, i, d, decision: resolve(root,token,a,t,u,i,d,decision)))
                        self.assertEqual(db.execute('SELECT profile_version FROM user_profile_state WHERE app_id=%s',(app,)).fetchone()[0],11)
                    eighth,_=candidate(8,11)
                    from services.user_profile.erase import erase_profile
                    from services.user_profile.claims import ClaimNotFound
                    def erase_after_prepare(*args,**kwargs):
                        outcome=original(*args,**kwargs)
                        self.assertEqual(outcome,'prepared')
                        with psycopg.connect(pd) as db:
                            erase_profile(db,identity,'u',{'expected_profile_version':12},'erase')
                        return outcome
                    with patch.object(coordinator,'prepare',side_effect=erase_after_prepare):
                        with self.assertRaises(ClaimNotFound):
                            confirm(lambda:psycopg.connect(pd),identity,'u',eighth,
                                    {'action':'confirm','expected_profile_version':12,'expected_revision':1},'confirm8',None)
                    with psycopg.connect(pd,autocommit=True) as db:
                        self.assertTrue(run_once(db,{(app,'studio'):app},
                            lambda token, a, t, u, i, d, decision: resolve(root,token,a,t,u,i,d,decision)))
                        self.assertEqual(db.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',(app,)).fetchone()[0],0)
        finally:
            server.should_exit=True; thread.join(timeout=10); sock.close()
