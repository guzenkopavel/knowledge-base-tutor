from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.memory.engine_queue import register_outbox
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window
from services.memory.profile_extraction import extract_candidates
from services.memory.profile_extraction_windows import capture, issue_window
from services.memory.register_contact import register_contact
from services.memory.scope import ContactNotAuthorized


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ExtractionWindowTest(unittest.TestCase):
    def test_revocation_during_extraction_and_isolation(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps = ('extraction-window-a', 'extraction-window-b')
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in apps:
                register(db, {'app_id': app, 'config_revision': 1, 'config': {'memory_mode': 'standard',
                    'allowed_memory_policies':['standard','read-previous','off'],
                    'profile_integration': True, 'profile_evidence': {'enabled': True},
                    'profile_extraction': {'enabled': True}}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': ['session.open', 'event.write', 'owner.manage', 'product.policy'], 'tenants': ['studio']}})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                    'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def post(app, path, body, key):
            response = client.post('/v1/' + path, json=body,
                headers={'Authorization': 'Bearer ' + app, 'Idempotency-Key': key})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()
        sessions, receipts = {}, {}
        for app in apps:
            session = post(app, 'sessions', {'client_session': 'same', 'select': {'user': 'u', 'persona': 'p',
                'channel': 'web', 'audience': 'private'}}, 'open')
            sessions[app] = session
            receipts[app] = post(app, 'sessions/' + session['session_id'] + '/events', {
                'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e', 'turn_id': 't',
                'source_id': 's', 'source_rev': 1, 'speaker': 'u', 'role': 'user', 'origin': 'conversation',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, 'event')
        definition = {'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': True, 'action_axis': None}
        class Engine:
            def profile_proposals(self, bank, sources, fields):
                return [{'source': sources[0]['id'], 'field': 'music.instrument', 'value': 'альте'}]
            def verify_profile_hypotheses(self,bank,sources,proposals): return set(range(len(proposals)))
        with psycopg.connect(dsn, autocommit=True) as db:
            while register_outbox(db): pass
            snapshots = {}
            for app in apps:
                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (app,))
                pin_published(db)
                bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s', (app,)).fetchone()[0]
                with db.transaction():
                    window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                    enqueue_window(db, window)
                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                snapshots[app] = capture(db, window)
                self.assertEqual(snapshots[app]['sources'][0]['at'],
                    db.execute('SELECT event FROM memory_event_revisions WHERE app_id=%s AND source_id=%s',
                               (app,'s')).fetchone()[0]['meta']['at'])
            proposals = {app: extract_candidates(Engine(), snap['bank'],
                [{'id': s['id'], 'text': s['text']} for s in snap['sources']], [definition])
                for app, snap in snapshots.items()}
            app = apps[0]
            self.assertEqual(snapshots[app]['extractor'],'hindsight')
            with self.assertRaisesRegex(RuntimeError,'rollback switch'), db.transaction():
                db.execute("UPDATE applications SET config=jsonb_set(config,'{profile_extraction,extractor}',"
                           "'\"memobase\"'),config_revision=config_revision+1 WHERE app_id=%s",(app,))
                self.assertEqual(capture(db,snapshots[app]['window'])['extractor'],'memobase')
                self.assertEqual(capture(db,snapshots[apps[1]]['window'])['extractor'],'hindsight')
                with self.assertRaises(ContactNotAuthorized):
                    issue_window(db,snapshots[app],proposals[app],[definition])
                raise RuntimeError('rollback switch')
            post(app, 'sessions/' + sessions[app]['session_id'] + '/commands', {'op': 'forget', 'area': 'relation',
                'if_version': receipts[app]['stamp']['version'], 'target': {'source': receipts[app]['source']}}, 'forget')
            with self.assertRaises(ValueError):
                issue_window(db, snapshots[app], proposals[app], [definition])
            with db.transaction(), self.assertRaises(ContactNotAuthorized):
                issue_window(db, snapshots[app], proposals[app], [definition])
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_proofs WHERE app_id=%s', (app,)).fetchone()[0], 0)
            other = apps[1]
            with db.transaction():
                accepted = issue_window(db, snapshots[other], proposals[other], [definition])
                self.assertEqual(accepted[0]['fact']['kind'], 'hypothesis')
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_proofs WHERE app_id=%s', (other,)).fetchone()[0], 1)
            # The same speaker can role-play inside an explicit scene. Such a
            # source is eligible pair memory but cannot become profile evidence.
            with db.transaction():
                register_contact(db, {'app_id':other, 'tenant':'studio', 'principal':'backend', 'user':'u',
                    'persona':'p', 'relation':'r', 'channel':'web', 'audience':'private', 'scene':'stage',
                    'speakers':[{'role':'user','id':'u'}]})
            staged = post(other, 'sessions', {'client_session':'scene', 'select':{'user':'u','persona':'p',
                'channel':'web','audience':'private','scene':'stage'}}, 'open-scene')
            scene_event = post(other, 'sessions/'+staged['session_id']+'/events', {
                'write_ref':staged['write_ref'],'policy_epoch':staged['stamp']['policy_epoch'],
                'branch_rev':staged['stamp']['branch_rev'],'event':{'meta':{'event_id':'scene-event',
                'turn_id':'scene-turn','source_id':'scene-source','source_rev':1,'speaker':'u','role':'user',
                'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}}, 'scene-event')
            while register_outbox(db): pass
            source_id=scene_event['source']['id']
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(source_id,))
            pin_published(db)
            bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s',(source_id,)).fetchone()[0]
            with db.transaction():
                scene_window=capture_window(db,(other,'studio','u','p'),bank)
                enqueue_window(db,scene_window)
                db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(scene_window,))
            scene_snapshot=capture(db,scene_window)
            self.assertNotIn(source_id,[item['id'] for item in scene_snapshot['sources']])
            from services.memory.profile_extraction import issue_candidates
            with db.transaction(), self.assertRaises(ContactNotAuthorized):
                issue_candidates(db,other,'studio','u',source_id,1,
                    [{'field':'music.instrument','value':'альте','start':11,'end':16}],[definition])
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_proofs WHERE app_id=%s',(other,)).fetchone()[0],1)
            # A pause invalidates already captured extraction windows, and a
            # message from the disabled interval cannot be replayed later.
            sid=sessions[other]['session_id']
            paused=post(other,'sessions/'+sid+'/commands',{'op':'set_policy','policy_ref':'read-previous',
                'if_version':scene_event['stamp']['version']},'pause-extraction')
            with db.transaction(), self.assertRaises(ContactNotAuthorized):
                issue_window(db,snapshots[other],proposals[other],[definition])
            paused_event={'write_ref':sessions[other]['write_ref'],
                'policy_epoch':paused['stamp']['policy_epoch'],'branch_rev':paused['stamp']['branch_rev'],
                'event':{'meta':{'event_id':'pause-event','turn_id':'pause-turn','source_id':'pause-source',
                'source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':'Я играю на скрипке'}}}
            denied=client.post('/v1/sessions/'+sid+'/events',json=paused_event,
                headers={'Authorization':'Bearer '+other,'Idempotency-Key':'pause-event'})
            self.assertEqual(denied.json()['code'],'memory_disabled')
            enabled=post(other,'sessions/'+sid+'/commands',{'op':'set_policy','policy_ref':'standard',
                'if_version':paused['stamp']['version']},'resume-extraction')
            replay=paused_event | {'write_ref':enabled['write_ref'],'policy_epoch':enabled['stamp']['policy_epoch']}
            denied=client.post('/v1/sessions/'+sid+'/events',json=replay,
                headers={'Authorization':'Bearer '+other,'Idempotency-Key':'pause-replay'})
            self.assertEqual(denied.json()['code'],'stale_context')
            self.assertEqual(db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='pause-source'",(other,)).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_proofs WHERE app_id=%s',(other,)).fetchone()[0],1)


if __name__ == '__main__':
    unittest.main()
