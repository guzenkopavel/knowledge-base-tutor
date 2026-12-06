from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from unittest.mock import patch
import unittest

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register, revoke
from services.memory.register_contact import register_contact

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class MemorySessionTest(unittest.TestCase):
    def test_registered_named_policy_is_scoped_and_changes_epoch(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        policy={'mode':'standard','reminders':{'create':True,'dispatch':True,'channels':['web'],
            'quiet_hours':{'zone':'Asia/Novosibirsk','start':'22:00','end':'10:00'}}}
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in ('named-policy-a','named-policy-b'):
                config={'memory_mode':'standard','allowed_memory_policies':['standard','quiet-until-10'],
                        'memory_policies':{'quiet-until-10':policy}} if app.endswith('a') else {
                        'memory_mode':'standard','allowed_memory_policies':['standard']}
                register(db,{'app_id':app,'config_revision':1,'config':config,'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['session.open','event.write','product.policy'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':'mira','relation':'r','channel':'web','audience':'private'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for app in ('named-policy-a','named-policy-b'):
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            opened=client.post('/v1/sessions',headers=headers,json={'client_session':'chat','select':{
                'user':'u7','persona':'mira','channel':'web','audience':'private'}})
            self.assertEqual(opened.status_code,200,opened.text)
            command=client.post('/v1/sessions/'+opened.json()['session_id']+'/commands',
                headers=headers | {'Idempotency-Key':'change'},json={'op':'set_policy','policy_ref':'quiet-until-10',
                    'if_version':opened.json()['stamp']['version']})
            if app.endswith('a'):
                self.assertEqual(command.status_code,200,command.text)
                self.assertEqual(command.json()['stamp']['policy_epoch'],opened.json()['stamp']['policy_epoch']+1)
                self.assertNotEqual(command.json()['write_ref'],opened.json()['write_ref'])
            else:
                self.assertEqual(command.status_code,403,command.text)

    def test_scope_idempotency_concurrency_rotation_and_current_policy(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app, mode in [('a', 'standard'), ('b', 'read-previous')]:
                for suffix in ['', '-rotated']:
                    token = app + suffix
                    register(db, {'app_id': app, 'config_revision': 1, 'config': {'memory_mode': mode, 'allowed_memory_policies': ['standard', 'read-previous', 'off']},
                        'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                        'principal': 'backend', 'permissions': ['session.open', 'session.read', 'event.write', 'product.policy', 'transient.compact'],
                        'tenants': ['studio']}})
                grant = {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                         'persona': 'mira', 'relation': 'pair-' + app, 'channel': 'web', 'audience': 'private'}
                register_contact(db, grant)
                register_contact(db, grant | {'scene': 'story', 'branch': 'alternate'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        payload = {'client_session': 'chat-1', 'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}
        def post(token, body=payload, key='key-1'):
            return client.post('/v1/sessions', json=body, headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key})
        # Concurrent identical retries must produce exactly one session.
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: post('a'), range(8)))
        self.assertTrue(all(r.status_code == 200 for r in responses), [(r.status_code, r.text) for r in responses])
        first = responses[0].json()
        self.assertEqual(len({r.json()['session_id'] for r in responses}), 1)
        self.assertEqual(first['scope']['relation'], 'pair-a')
        self.assertEqual(first['access'], {'read': True, 'write': True})
        self.assertIsNotNone(first['write_ref'])
        other = post('b').json()
        self.assertNotEqual(first['session_id'], other['session_id'])
        self.assertEqual(other['scope']['relation'], 'pair-b')
        self.assertEqual(other['access'], {'read': True, 'write': False})
        self.assertIsNone(other['write_ref'])
        changed = payload | {'select': payload['select'] | {'scene': 'story', 'branch': 'alternate'}}
        self.assertEqual(post('a', changed).json()['code'], 'idempotency_conflict')
        self.assertEqual(post('a', changed, 'key-2').json()['code'], 'version_conflict')
        new_session = changed | {'client_session': 'chat-story'}
        self.assertEqual(post('a', new_session, 'key-3').status_code, 200)
        ungranted = payload | {'client_session': 'chat-unknown', 'select': payload['select'] | {'branch': 'unknown'}}
        self.assertEqual(post('a', ungranted, 'key-4').status_code, 403)
        self.assertEqual(post('a', payload | {'unexpected': 'x'}).status_code, 400)
        with psycopg.connect(dsn) as db:
            revoke(db, hashlib.sha256(b'a').hexdigest())
        self.assertEqual(post('a').status_code, 401)
        sid = first['session_id']
        def policy(body, key):
            return client.post('/v1/sessions/' + sid + '/commands', json=body,
                headers={'Authorization': 'Bearer a-rotated', 'Idempotency-Key': key})
        disable = {'op': 'set_policy', 'policy_ref': 'read-previous', 'if_version': 0}
        off = policy(disable, 'disable')
        self.assertEqual(off.status_code, 200, off.text)
        self.assertEqual(off.json()['stamp']['version'], 1)
        self.assertFalse(off.json()['access']['write'])
        self.assertEqual(policy(disable, 'disable').json(), off.json())
        self.assertEqual(policy(disable | {'policy_ref': 'off'}, 'disable').json()['code'], 'idempotency_conflict')
        self.assertEqual(policy(disable, 'stale').json()['code'], 'version_conflict')
        current = post('a-rotated').json()
        self.assertEqual(current['session_id'], first['session_id'])
        self.assertEqual(current['stamp']['policy_epoch'], first['stamp']['policy_epoch'] + 1)
        self.assertFalse(current['access']['write'])
        self.assertIsNone(current['write_ref'])
        enable = {'op': 'set_policy', 'policy_ref': 'standard', 'if_version': 1}
        enabled = policy(enable, 'enable')
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertTrue(enabled.json()['access']['write'])
        self.assertNotEqual(enabled.json()['write_ref'], first['write_ref'])
        self.assertNotIn('write_ref', policy(disable, 'disable').json())
        concurrent = {'op': 'set_policy', 'policy_ref': 'off', 'if_version': 2}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda key: policy(concurrent, key), ['race-1', 'race-2']))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        state = client.get('/v1/sessions/' + sid + '/state', headers={'Authorization': 'Bearer a-rotated'})
        self.assertEqual(state.status_code, 200, state.text)
        self.assertEqual((state.json()['snapshot_seq'], state.json()['tail'], state.json()['coverage']['facts']),
                         (0, [], 'not_requested'))
        self.assertEqual(client.get('/v1/sessions/' + sid + '/state',
            headers={'Authorization': 'Bearer b'}).status_code, 403)
        compact_url = '/v1/sessions/' + sid + '/compact'
        def row(seq, turn, data):
            return {'seq': seq, 'event': {'meta': {'event_id': f'e{seq}', 'turn_id': turn,
                'source_id': f's{seq}', 'source_rev': 1, 'speaker': 'u7', 'role': 'user',
                'origin': 'conversation', 'at': '2026-12-01T10:00:00Z', 'modality': 'text'}, 'data': data}}
        transcript = {'mode': 'transient', 'max_through_seq': 2, 'keep_recent_turns': 0,
            'budget': {'tokens': 8192, 'encoding': 'o200k_base'}, 'rows': [
                row(1, 't1', {'kind': 'message', 'stage': 'final_input', 'text': 'Секретная репетиция'}),
                row(2, 't1', {'kind': 'turn_end'}),
                row(3, 't2', {'kind': 'tool_call', 'call_id': 'call', 'name': 'search', 'arguments': '{}'})]}
        transient_point = {'text': 'Планируется репетиция', 'sources': [{'authority': 'client', 'id': 's1', 'rev': 1}]}
        with psycopg.connect(dsn) as db:
            before = [db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                      for table in ('memory_event_sources', 'memory_checkpoints', 'memory_outbox')]
        with patch('services.memory.compact.summarize', return_value=[transient_point]):
            compacted = client.post(compact_url, json=transcript, headers={'Authorization': 'Bearer a-rotated'})
        self.assertEqual(compacted.status_code, 200, compacted.text)
        result = compacted.json()
        self.assertEqual((result['mode'], result['snapshot_seq'], result['checkpoint_id']), ('transient', 3, None))
        self.assertEqual(result['summary']['points'], [transient_point])
        self.assertEqual(result['open_calls'][0]['source'], {'authority': 'client', 'id': 's3', 'rev': 1})
        self.assertEqual(result['coverage']['facts'], 'not_requested')
        late_delivery = transcript | {'rows': [
            row(1, 't1', {'kind': 'message', 'stage': 'generated', 'text': 'hello SECRET'}),
            row(2, 't1', {'kind': 'turn_end'}),
            row(3, 't1', {'kind': 'delivery', 'target': {'authority': 'client', 'id': 's1', 'rev': 1},
                          'confirmed': 'shown', 'prefix_chars': 5})]}
        with patch('services.memory.compact.summarize', return_value=[]) as transient_model:
            compacted_late = client.post(compact_url, json=late_delivery,
                                         headers={'Authorization': 'Bearer a-rotated'})
        self.assertEqual(compacted_late.status_code, 200, compacted_late.text)
        self.assertIn('hello', str(transient_model.call_args))
        self.assertNotIn('SECRET', str(transient_model.call_args))
        if os.environ.get('LIVE_COMPACT_TEST') == '1':
            live = client.post(compact_url, json=transcript, headers={'Authorization': 'Bearer a-rotated'})
            self.assertEqual(live.status_code, 200, live.text)
            self.assertTrue(live.json()['summary']['points'])
            self.assertTrue(all(ref['authority'] == 'client' for point in live.json()['summary']['points']
                                for ref in point['sources']))
        with psycopg.connect(dsn) as db:
            after = [db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                     for table in ('memory_event_sources', 'memory_checkpoints', 'memory_outbox')]
        self.assertEqual(before, after)
        self.assertEqual(client.post(compact_url, json=transcript, headers={'Authorization': 'Bearer b'}).status_code, 403)
        invalid = transcript | {'rows': [transcript['rows'][2], transcript['rows'][0]]}
        self.assertEqual(client.post(compact_url, json=invalid, headers={'Authorization': 'Bearer a-rotated'}).json()['code'], 'invalid_event')
        invalid = transcript | {'rows': [row(1, 't1', {'kind': 'delivery', 'target': {'authority': 'service',
                   'id': 'foreign', 'rev': 1}, 'confirmed': 'shown', 'prefix_chars': 1})]}
        self.assertEqual(client.post(compact_url, json=invalid, headers={'Authorization': 'Bearer a-rotated'}).status_code, 400)
        def revoke_during_compact(*_args, **_kwargs):
            with psycopg.connect(dsn) as db:
                revoke(db, hashlib.sha256(b'a-rotated').hexdigest())
            return [transient_point]
        with patch('services.memory.compact.summarize', side_effect=revoke_during_compact):
            revoked = client.post(compact_url, json=transcript, headers={'Authorization': 'Bearer a-rotated'})
        self.assertEqual(revoked.status_code, 403, revoked.text)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_sessions WHERE app_id='a' AND client_session='chat-1'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_outbox WHERE app_id='a'").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_policy_intervals WHERE app_id='a' AND paused_until IS NOT NULL").fetchone()[0], 1)
