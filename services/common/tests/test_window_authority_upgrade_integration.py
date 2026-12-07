"""Verify old window manifests fail closed across the actual 0069 upgrade."""
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from uuid import uuid4

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import ROOT, migrate
from services.common.register import register
from services.memory.engine_windows import capture_window, window_current
from services.memory.engine_worker import run_once
from services.memory.events import append_event
from services.memory.register_contact import register_contact
from services.memory.sessions import open_session


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class WindowAuthorityUpgradeTest(unittest.TestCase):
    def test_old_window_is_closed_and_fresh_manifest_is_distinct(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app='window-upgrade'
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'services/common').mkdir(parents=True)
            shutil.copy(ROOT/'services/common/registry.sql',root/'services/common/registry.sql')
            target=root/'services/memory/migrations'
            target.mkdir(parents=True)
            for migration in (ROOT/'services/memory/migrations').glob('*.sql'):
                if migration.name < '0069_':
                    shutil.copy(migration,target/migration.name)
            with psycopg.connect(dsn) as db:
                migrate(db,'memory',root)
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'r','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
            identity=PostgresCredentialRegistry(lambda:psycopg.connect(dsn)).authenticate('Bearer '+app)
            with psycopg.connect(dsn) as db:
                session=open_session(db,identity,{'client_session':'same','select':{'user':'u','persona':'p',
                    'channel':'web','audience':'private'}},'open')
                append_event(db,identity,session['session_id'],{'write_ref':session['write_ref'],
                    'policy_epoch':session['stamp']['policy_epoch'],'branch_rev':session['stamp']['branch_rev'],
                    'event':{'meta':{'event_id':'e','turn_id':'t','source_id':'s','source_rev':1,'speaker':'u',
                    'role':'user','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                    'data':{'kind':'message','stage':'final_input','text':'before upgrade'}}},'event')
            with psycopg.connect(dsn,autocommit=True) as db:
                outbox,source=db.execute('''SELECT o.outbox_id,s.service_id FROM memory_outbox o
                    JOIN memory_event_sources s ON s.service_id=o.payload->>'source_id'
                    WHERE o.app_id=%s AND o.kind='source.created' ''',(app,)).fetchone()
                job,bank=uuid4(),'bank-before-upgrade'
                db.execute('''INSERT INTO memory_engine_jobs
                    (job_id,outbox_id,app_id,tenant_id,user_id,persona_id,source_id,source_rev,bank_id,document_id)
                    VALUES (%s,%s,%s,'studio','u','p',%s,1,%s,'doc-before-upgrade')''',(job,outbox,app,source,bank))
                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE job_id=%s",(job,))
                db.execute('''INSERT INTO memory_engine_windows
                    (window_id,app_id,tenant_id,user_id,persona_id,bank_id,policy_epoch)
                    VALUES ('pre-upgrade',%s,'studio','u','p',%s,1)''',(app,bank))
                db.execute("INSERT INTO memory_engine_window_members(window_id,job_id,source_rev) VALUES ('pre-upgrade',%s,1)",(job,))
                migrate(db,'memory')
                self.assertEqual(db.execute('SELECT operation_id FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],job)
                with db.transaction():
                    self.assertFalse(window_current(db,'pre-upgrade'))
                    # The old retain also has no provable authorization and
                    # cannot be the basis of a newly captured window.
                    self.assertIsNone(capture_window(db,(app,'studio','u','p'),bank))
                class Engine:
                    deleted=[]
                    submitted=[]
                    def retire_document(self,bank,document,operation): return True
                    def delete(self,bank,document): self.deleted.append(document)
                    def submit(self,bank,document,operation,text): self.submitted.append((document,operation))
                    def operation(self,bank,operation): return 'completed'
                engine=Engine()
                self.assertTrue(run_once(db,engine))
                self.assertEqual(engine.deleted,['doc-before-upgrade'])
                run_once(db,engine)
                self.assertTrue(run_once(db,engine))
                self.assertNotEqual(engine.submitted[0][0],'doc-before-upgrade')
                self.assertNotEqual(engine.submitted[0][1],job)
                db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
                self.assertTrue(run_once(db,engine))
                with db.transaction():
                    fresh=capture_window(db,(app,'studio','u','p'),bank)
                    self.assertNotEqual(fresh,'pre-upgrade')
                    self.assertTrue(window_current(db,fresh))


if __name__ == '__main__':
    unittest.main()
