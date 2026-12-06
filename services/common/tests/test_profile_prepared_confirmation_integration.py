"""PostgreSQL's prepared participant; no public confirmation is enabled."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import os
import subprocess
import time
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.profile_confirmation import ConfirmationConflict
from services.memory.profile_prepared_confirmation import (prepare, finish as participant_finish,
    finish_digest, _identifiers)
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class PreparedConfirmationTest(unittest.TestCase):
    def test_prepared_lock_survives_disconnect_and_resolves_with_scope(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('prepared-confirm-a','prepared-confirm-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,
                    'config':{'memory_mode':'standard','profile_evidence':{'enabled':True}},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'profile',
                      'permissions':['session.open','event.write','profile.evidence','profile.confirm_evidence'],
                      'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'profile','user':'u','persona':'p',
                    'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        registry=PostgresCredentialRegistry(lambda: psycopg.connect(dsn))
        identities={app:registry.authenticate('Bearer '+app) for app in apps}
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        requests={}; sources={}
        from services.memory.profile_evidence import issue
        for app in apps:
            h={'Authorization':'Bearer '+app}
            response=client.post('/v1/sessions',headers=h | {'Idempotency-Key':'open'},json={
                'client_session':'same','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(response.status_code,200,response.text)
            session=response.json()
            response=client.post('/v1/sessions/'+session['session_id']+'/events',headers=h | {'Idempotency-Key':'e'},json={
                'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                'source_id':'s','source_rev':1,'role':'user','speaker':'u','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
            self.assertEqual(response.status_code,200,response.text)
            source=response.json()['source']['id']; sources[app]=source
            fact={'field':'music.instrument','value':'альт','kind':'hypothesis'}
            with psycopg.connect(dsn) as db:
                proof=issue(db,app,'studio','u',source,1,fact,{})['proof']
            requests[app]={'user':'u','intent_id':'same','claim_id':'same','claim_revision':1,
                           'profile_version':2,'fact':fact,'qualifier':{},'proofs':[proof]}
        a,b=apps
        # Exercise the private HTTP transport with scoped service credentials.
        from services.user_profile import confirmation_transport as transport
        from services.user_profile.memory_evidence_client import EvidenceUnavailable
        def post(url, **kwargs):
            kwargs.pop('allow_redirects')
            kwargs.pop('timeout')
            return client.post(url.removeprefix('http://memory'), **kwargs)
        http_body=requests[b] | {'intent_id':'http-recovery'}
        digest=_identifiers(b,'studio',identities[b].principal,http_body)[2]
        with self.assertRaises(EvidenceUnavailable):
            transport.prepare('http://memory',b,a,'studio',http_body,post=post)
        self.assertEqual(transport.prepare('http://memory',b,b,'studio',http_body,post=post),'prepared')
        with self.assertRaises(EvidenceUnavailable):
            transport.resolve('http://memory',b,b,'studio','u','http-recovery',bytes(32),'commit',post=post)
        self.assertEqual(transport.resolve('http://memory',b,b,'studio','u','http-recovery',digest,
                                           'commit',post=post),'committed')
        self.assertEqual(transport.resolve('http://memory',b,b,'studio','u','http-recovery',digest,
                                           'commit',post=post),'committed')
        # Recover across both owner databases and the actual private HTTP API.
        from services.user_profile.confirmation_journal import canonical_hash, decide, intent_id, register as journal_register
        from services.user_profile.confirmation_recovery import run_once
        profile_dsn=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        scope=(b,'studio','u')
        with psycopg.connect(profile_dsn) as profile_db:
            migrate(profile_db,'user-profile')
            with profile_db.transaction():
                for key in ('recover-commit','recover-abort'):
                    recovery_body=requests[b] | {'intent_id':intent_id(scope,'owner',key)}
                    recovery_digest=_identifiers(b,'studio',identities[b].principal,recovery_body)[2]
                    journal_register(profile_db,scope,'owner',key,'same',canonical_hash(key),recovery_digest)
                    self.assertEqual(transport.prepare('http://memory',b,b,'studio',recovery_body,post=post),'prepared')
                decide(profile_db,scope,'owner','recover-commit','commit')
        def send(token, app, tenant, user, intent, request_hash, decision):
            return transport.resolve('http://memory',token,app,tenant,user,intent,request_hash,decision,post=post)
        lost=[]
        def lost_reply(*args):
            result=send(*args)
            lost.append(result)
            raise TimeoutError('simulated lost response')
        with psycopg.connect(profile_dsn,autocommit=True) as profile_db:
            self.assertTrue(run_once(profile_db,{(b,'studio'):b},lost_reply))
            self.assertEqual(lost,['committed'])
            self.assertIsNone(profile_db.execute('''SELECT resolved_at FROM user_profile_confirmation_decisions
              WHERE intention_key='recover-commit' ''').fetchone()[0])
            self.assertTrue(run_once(profile_db,{(b,'studio'):b},send))
            profile_db.execute('''UPDATE user_profile_confirmation_decisions SET next_attempt=clock_timestamp()
              WHERE intention_key='recover-commit' ''')
            self.assertTrue(run_once(profile_db,{(b,'studio'):b},send))
            rows=profile_db.execute('''SELECT decision,resolved_at IS NOT NULL FROM user_profile_confirmation_decisions
              WHERE app_id=%s ORDER BY intention_key''',(b,)).fetchall()
            self.assertEqual(rows,[('abort',True),('commit',True)])
        def finish(db,identity,app,tenant,body,decision):
            with psycopg.connect(dsn) as guard:
                return participant_finish(db,identity,app,tenant,body,decision,guard_connection=guard)
        # Closing the preparing connection models a lost reply or process death.
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(prepare(db,identities[a],a,'studio',requests[a]),'prepared')
        # Prepared locks and receipt survive an actual server restart as well
        # as loss of the participant process.
        container=os.environ['TEST_CONTAINER']
        subprocess.run(['docker','restart',container],check=True,stdout=subprocess.DEVNULL)
        for _ in range(60):
            result=subprocess.run(['docker','exec',container,'pg_isready','-U','postgres'],
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if result.returncode == 0:
                break
            time.sleep(.2)
        else:
            self.fail('PostgreSQL did not restart')
        # Docker may allocate a new ephemeral host port after restart.
        published=subprocess.check_output(['docker','port',container,'5432/tcp'],text=True).strip().splitlines()[0]
        dsn=dsn.replace(':'+os.environ['TEST_PG_PORT']+'/',':'+published.rsplit(':',1)[1]+'/')
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(prepare(db,identities[a],a,'studio',requests[a]),'prepared')
            with self.assertRaises(ConfirmationConflict):
                prepare(db,identities[a],a,'studio',requests[a] | {'profile_version':3})
            # An old one-phase receipt with the same intent must never be
            # interpreted as a committed two-phase decision.
            from services.memory.profile_confirmation import confirm as legacy_confirm
            self.assertEqual(legacy_confirm(db,identities[b],b,'studio',requests[b]),{'confirmed':True})
            self.assertEqual(prepare(db,identities[b],b,'studio',requests[b]),'prepared')
            self.assertEqual(finish(db,identities[b],b,'studio',requests[b],'commit'),'committed')
            self.assertEqual(finish(db,identities[b],b,'studio',requests[b],'commit'),'committed')
        def revoke():
            with psycopg.connect(dsn) as db:
                db.execute("SET LOCAL lock_timeout='250ms'")
                db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(sources[a],))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                pool.submit(revoke).result(timeout=5)
        # The coordinator's abort releases locks; revocation then wins and a
        # new intent is ineligible. No success receipt was committed for A.
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(finish(db,identities[a],a,'studio',requests[a],'abort'),'aborted')
            self.assertEqual(finish(db,identities[a],a,'studio',requests[a],'abort'),'aborted')
            self.assertEqual(prepare(db,identities[a],a,'studio',requests[a]),'aborted')
            with self.assertRaises(ConfirmationConflict):
                finish(db,identities[a],a,'studio',requests[a],'commit')
        revoke()
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(prepare(db,identities[a],a,'studio',requests[a] | {'intent_id':'new'}),'ineligible')
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_prepared_receipts WHERE app_id=%s',(a,)).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_prepared_receipts WHERE app_id=%s',(b,)).fetchone()[0],3)
            self.assertEqual(db.execute("SELECT count(*) FROM pg_prepared_xacts WHERE gid LIKE 'pc1-%%'").fetchone()[0],0)
        # An abort racing an in-flight request must not acknowledge until the
        # participant is fenced, even before it becomes visible as prepared.
        import services.memory.profile_prepared_confirmation as participant
        real_check=participant.check_ingest
        admitted,release=Event(),Event()
        delayed=requests[b] | {'intent_id':'delayed'}
        def hold(*args,**kwargs):
            admitted.set()
            if not release.wait(10):
                raise TimeoutError('test did not release prepare')
            return real_check(*args,**kwargs)
        def start_prepare():
            with psycopg.connect(dsn,autocommit=True) as db:
                return prepare(db,identities[b],b,'studio',delayed)
        with patch.object(participant,'check_ingest',side_effect=hold), ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(start_prepare)
            self.assertTrue(admitted.wait(5))
            try:
                with psycopg.connect(dsn,autocommit=True) as db:
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        finish(db,identities[b],b,'studio',delayed,'abort')
            finally:
                release.set()
            self.assertEqual(future.result(timeout=10),'prepared')
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(finish(db,identities[b],b,'studio',delayed,'abort'),'aborted')
            self.assertEqual(prepare(db,identities[b],b,'studio',delayed),'aborted')
            self.assertEqual(db.execute("SELECT count(*) FROM pg_prepared_xacts WHERE gid LIKE 'pc1-%%'").fetchone()[0],0)
        concurrent=requests[b] | {'intent_id':'concurrent-resolution'}
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(prepare(db,identities[b],b,'studio',concurrent),'prepared')
        barrier=Barrier(2); real_prepared=participant._prepared
        def concurrent_read(*args):
            rows=real_prepared(*args)
            barrier.wait(timeout=5)
            return rows
        def commit():
            with psycopg.connect(dsn,autocommit=True) as db:
                return finish(db,identities[b],b,'studio',concurrent,'commit')
        with patch.object(participant,'_prepared',side_effect=concurrent_read), ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(commit) for _ in range(2)]
            self.assertEqual([future.result(timeout=10) for future in futures],['committed','committed'])
        # Recovery needs only a non-content digest: wrong digest cannot resolve
        # another request, and identical local IDs stay isolated by app.
        recovery=requests[b] | {'intent_id':'digest-recovery'}
        digest=_identifiers(b,'studio',identities[b].principal,recovery)[2]
        with psycopg.connect(dsn,autocommit=True) as db, psycopg.connect(dsn) as guard:
            self.assertEqual(prepare(db,identities[b],b,'studio',recovery),'prepared')
            with self.assertRaises(ConfirmationConflict):
                finish_digest(db,identities[b],b,'studio','u','digest-recovery',bytes(32),
                              'commit',guard_connection=guard)
            self.assertEqual(finish_digest(db,identities[a],a,'studio','u','digest-recovery',digest,
                                           'commit',guard_connection=guard),'missing')
            self.assertEqual(finish_digest(db,identities[b],b,'studio','u','digest-recovery',digest,
                                           'commit',guard_connection=guard),'committed')
            self.assertEqual(finish_digest(db,identities[b],b,'studio','u','digest-recovery',digest,
                                           'commit',guard_connection=guard),'committed')
            with self.assertRaises(ValueError):
                finish_digest(db,identities[b],b,'studio','u','digest-recovery',b'short',
                              'abort',guard_connection=guard)
        # A rotated recovery credential is distinct from the credential held
        # by the prepared transaction. It must stay valid through resolution.
        token='prepared-confirm-b-rotated'
        with psycopg.connect(dsn) as db:
            register(db,{'app_id':b,'config_revision':1,
                'config':{'memory_mode':'standard','profile_evidence':{'enabled':True}},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'profile',
                  'permissions':['session.open','event.write','profile.evidence','profile.confirm_evidence'],
                  'tenants':['studio']}})
        rotated=PostgresCredentialRegistry(lambda: psycopg.connect(dsn)).authenticate('Bearer '+token)
        credential_request=requests[b] | {'intent_id':'credential-revocation'}
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(prepare(db,identities[b],b,'studio',credential_request),'prepared')
        def try_revoke_credential():
            with psycopg.connect(dsn) as db:
                db.execute("SET LOCAL lock_timeout='250ms'")
                db.execute('UPDATE credentials SET revoked_at=clock_timestamp() WHERE credential_digest=%s',
                           (hashlib.sha256(token.encode()).digest(),))
        observed=[]
        def check_guard(*args):
            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    pool.submit(try_revoke_credential).result(timeout=5)
            observed.append(True)
            return real_prepared(*args)
        with patch.object(participant,'_prepared',side_effect=check_guard):
            with psycopg.connect(dsn,autocommit=True) as db:
                self.assertEqual(finish(db,rotated,b,'studio',credential_request,'commit'),'committed')
        self.assertTrue(observed)
        try_revoke_credential()
        from services.memory.scope import ContactNotAuthorized
        with psycopg.connect(dsn,autocommit=True) as db:
            with self.assertRaises(ContactNotAuthorized):
                finish(db,rotated,b,'studio',credential_request,'commit')
