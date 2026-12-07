"""Upgrade old scene extraction proofs without reviving their identifiers."""
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import ROOT, migrate
from services.common.register import register
from services.memory.events import append_event
from services.memory.profile_evidence import _digest, check_ingest, issue
from services.memory.register_contact import register_contact
from services.memory.sessions import open_session


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class SceneProofUpgradeTest(unittest.TestCase):
    def test_upgrade_invalidates_only_extracted_scene_proofs(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        fact = {'kind':'stated_fact','field':'music.instrument','value':'violin'}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            (root/'services/common').mkdir(parents=True)
            shutil.copy(ROOT/'services/common/registry.sql', root/'services/common/registry.sql')
            target=root/'services/memory/migrations'
            target.mkdir(parents=True)
            for migration in (ROOT/'services/memory/migrations').glob('*.sql'):
                if migration.name < '0067_':
                    shutil.copy(migration,target/migration.name)
            with psycopg.connect(dsn) as db:
                migrate(db,'memory',root)
                register(db,{'app_id':'scene-upgrade','config_revision':1,
                    'config':{'memory_mode':'standard','profile_evidence':{'enabled':True}},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(b'scene-upgrade').hexdigest(),'principal':'backend',
                        'permissions':['session.open','event.write','profile.evidence'],'tenants':['studio']}})
                for scene in ('','stage'):
                    contact={'app_id':'scene-upgrade','tenant':'studio','principal':'backend','user':'u',
                        'persona':'p','relation':'r','channel':'web','audience':'private',
                        'speakers':[{'role':'user','id':'u'}]}
                    if scene:
                        contact['scene']=scene
                    register_contact(db,contact)
            identity=PostgresCredentialRegistry(lambda:psycopg.connect(dsn)).authenticate('Bearer scene-upgrade')
            sources={}
            with psycopg.connect(dsn) as db:
                for scene in ('','stage'):
                    select={'user':'u','persona':'p','channel':'web','audience':'private'}
                    if scene:
                        select['scene']=scene
                    session=open_session(db,identity,{'client_session':'session-'+(scene or 'ordinary'),'select':select},'open')
                    event={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'event-'+(scene or 'ordinary'),
                        'turn_id':'turn','source_id':'source','source_rev':1,'speaker':'u','role':'user',
                        'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'I play violin'}}}
                    sources[scene]=append_event(db,identity,session['session_id'],event,'event')['source']['id']
                for label,scene in (('ordinary',''),('scene','stage'),('scene-base','stage'),('explicit','stage')):
                    value_hash=_digest(fact | {'value':{'explicit':'cello','scene-base':'guitar'}.get(label,'violin')}, {})
                    db.execute('''INSERT INTO memory_profile_proofs
                      (proof_id,dependency_id,app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
                      VALUES (%s,%s,'scene-upgrade','studio','u',%s,1,1,%s)''',
                      ('proof-'+label,'dep-'+label,sources[scene],value_hash))
                db.execute("""INSERT INTO memory_engine_windows(window_id,app_id,tenant_id,user_id,persona_id,bank_id,policy_epoch)
                  VALUES ('scene-upgrade-window','scene-upgrade','studio','u','p','bank',1)""")
                db.execute("INSERT INTO memory_profile_extraction_jobs(window_id) VALUES ('scene-upgrade-window')")
                for ordinal,label,scene in ((0,'scene','stage'),(1,'ordinary','')):
                    db.execute('''INSERT INTO memory_profile_extraction_items
                      (window_id,ordinal,source_id,source_revision,field,start_offset,end_offset,proof_id,owner_key,owner_version)
                      VALUES ('scene-upgrade-window',%s,%s,1,'music.instrument',0,3,%s,%s,0)''',
                      (ordinal,sources[scene],'proof-'+label,'key-'+label))
                db.execute('''INSERT INTO memory_profile_extraction_item_bases
                  (window_id,ordinal,source_id,source_revision,start_offset,end_offset,proof_id)
                  VALUES ('scene-upgrade-window',1,%s,1,0,3,'proof-scene-base')''',(sources['stage'],))
            with psycopg.connect(dsn) as db:
                migrate(db,'memory')
                statuses=dict(db.execute("SELECT proof_id,invalidated_at IS NOT NULL FROM memory_profile_proofs WHERE app_id='scene-upgrade'").fetchall())
                self.assertEqual(statuses,{'proof-scene':True,'proof-scene-base':True,
                                           'proof-ordinary':False,'proof-explicit':False})
                notices=db.execute("SELECT dependency_id,action FROM memory_profile_source_notices WHERE app_id='scene-upgrade'").fetchall()
                self.assertCountEqual(notices,[('dep-scene','access_changed'),('dep-scene-base','access_changed')])
                new=issue(db,'scene-upgrade','studio','u',sources['stage'],1,fact,{})
                self.assertNotEqual(new['proof'],'proof-scene')
            with psycopg.connect(dsn) as db:
                now=datetime.now(timezone.utc)
                body={'user':'u','fact':fact,'qualifier':{},'known_at':now,'as_of':now,'proof':'proof-scene'}
                self.assertFalse(check_ingest(db,identity,body,'scene-upgrade','studio')['eligible'])
                self.assertTrue(check_ingest(db,identity,body | {'proof':new['proof']},'scene-upgrade','studio')['eligible'])
                self.assertTrue(check_ingest(db,identity,body | {'proof':'proof-ordinary'},'scene-upgrade','studio')['eligible'])
                self.assertTrue(check_ingest(db,identity,body | {'proof':'proof-explicit',
                    'fact':fact | {'value':'cello'}},'scene-upgrade','studio')['eligible'])


if __name__ == '__main__':
    unittest.main()
