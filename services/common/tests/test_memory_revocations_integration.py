"""Lost acknowledgements and both orderings of a Memory v1 source revocation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact

PORT = os.environ.get('TEST_PG_PORT')
DSN = os.environ.get('TEST_MEMORY_DSN') or (
    f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory' if PORT else None)


@unittest.skipUnless(DSN, 'requires disposable PostgreSQL')
class MemoryEventFixture(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.token = 'rev-' + uuid4().hex
        with psycopg.connect(DSN) as db:
            migrate(db, 'memory')
            for app, principal, suffix in [(self.token, 'backend', ''), (self.token, 'backend', '-writer'),
                                           (self.token, 'other', '-other'), (self.token+'-foreign', 'backend', '-foreign')]:
                permissions = ['session.open', 'session.read', 'memory.search', 'event.write', 'product.policy']
                if suffix != '-other':
                    permissions.append('memory.context')
                if suffix != '-writer':
                    permissions.extend(['context.read', 'memory.write_explicit'])
                    permissions.append('owner.manage')
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['test'],
                              'config': {'memory_mode': 'standard', 'profile_integration': False,
                                         'allowed_memory_policies': ['standard', 'read-previous', 'off']},
                              'credential': {'sha256': hashlib.sha256((self.token+suffix).encode()).hexdigest(),
                                             'principal': principal, 'permissions': permissions, 'tenants': ['test']}})
                register_contact(db, {'app_id': app, 'tenant': 'test', 'principal': principal, 'user': 'user',
                                      'persona': 'character', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                                      'speakers': [{'role': 'user', 'id': 'user'}, {'role': 'agent', 'id': 'app'}]})
        env = patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': DSN})
        env.start()
        self.addCleanup(env.stop)
        self.restart()
        self.session = self.open('first')
        self.path = '/sessions/' + self.session['session_id']
        self.at = datetime.now(timezone.utc).isoformat()

    def restart(self):
        self.client = TestClient(create_app())
        self.addCleanup(self.client.close)

    def post(self, path, body, key, status=200, suffix=''):
        res = self.client.post('/v1'+path, json=body, headers={
            'Authorization': 'Bearer '+self.token+suffix, 'Idempotency-Key': key})
        self.assertIn(res.status_code, (status,) if isinstance(status, int) else status, res.text)
        return res.json()

    def open(self, name):
        return self.post('/sessions', {'client_session': name, 'select': {
            'user': 'user', 'persona': 'character', 'channel': 'web', 'audience': 'private'}}, 'open-'+name)

    def append(self, source, rev=1, data=None, status=200):
        body = {'write_ref': self.session['write_ref'], 'policy_epoch': self.session['stamp']['policy_epoch'],
                'branch_rev': self.session['stamp']['branch_rev'],
                'event': {'meta': {'event_id': source+str(rev), 'turn_id': 'turn', 'source_id': source,
                                   'source_rev': rev, 'speaker': 'app' if data else 'user',
                                   'role': 'agent' if data else 'user', 'origin': 'conversation',
                                   'at': self.at, 'modality': 'text'},
                          'data': data or {'kind': 'message', 'stage': 'final_input', 'text': source+str(rev)}}}
        return self.post(self.path+'/events', body, source+str(rev), status)

    def revoke(self, sources, key='revoke', status=200, suffix='', path=None):
        return self.post((path or self.path)+'/event-revocations', {'source_ids': sources}, key, status, suffix)



class MemoryRevocationTest(MemoryEventFixture):
    def test_scoped_recall_can_reopen_only_the_current_session(self):
        original_path = self.path
        self.session = self.open('parallel')
        self.path = '/sessions/' + self.session['session_id']
        parallel = self.append('topic')
        lookup = {'lookup': {'query': 'topic1'}, 'purpose': 'direct_answer', 'view': {'mode': 'live'},
                  'filters': {'area': 'relation', 'same_contact': True, 'current_session': True}}
        self.assertEqual(self.post(original_path+'/recall', lookup, 'first')['hits'], [])
        found = self.post(self.path+'/recall', lookup, 'parallel')
        self.assertTrue(found['coverage']['current_session'])
        self.assertEqual([hit['evidence']['ref'] for hit in found['hits']], [parallel['source']])

    def test_partial_lost_receipt_retry_while_paused_and_late_append(self):
        self.append('one')
        current = self.append('one', 2)
        paused = self.post(self.path+'/commands', {'op': 'set_policy', 'policy_ref': 'read-previous',
                                                    'if_version': current['stamp']['version']}, 'pause')
        first = self.revoke(['two', 'one'])
        self.assertEqual(first['source_ids'], ['one', 'two'])
        self.assertEqual(first['stamp']['version'], paused['stamp']['version']+1)
        self.restart()
        self.assertEqual(first, self.revoke(['one', 'two']))
        self.revoke(['one'], status=409)
        self.assertEqual(first['stamp'], self.revoke(['two', 'one'], 'again')['stamp'])
        self.post(self.path+'/commands', {'op': 'set_policy', 'policy_ref': 'standard',
                                          'if_version': first['stamp']['version']}, 'resume')
        self.session = self.open('first')
        for source, rev in [('one', 1), ('one', 2), ('one', 3), ('two', 1)]:
            self.append(source, rev, status=409)
        hits = self.post(self.path+'/recall', {'lookup': {'by_refs': [current['source']]},
                                                'purpose': 'direct_answer'}, 'lookup')
        self.assertFalse(hits['hits'])
        other = self.append('untouched')
        self.post(self.path+'/commands', {'op': 'forget', 'area': 'relation',
                  'target': {'source': other['source']}, 'if_version': other['stamp']['version']}, 'old-forget')
        self.append('untouched', status=409)

    def test_scope_and_validation(self):
        before = self.append('one')
        self.revoke(['one'], status=403, suffix='-writer')
        self.revoke(['one'], status=403, suffix='-foreign')
        self.revoke(['one'], suffix='-other')
        self.revoke(['one'], path='/sessions/'+self.open('second')['session_id'])
        for bad in ([], ['one', 'one'], ['a/b'], [str(i) for i in range(33)]):
            self.revoke(bad, status=400)
        self.assertEqual(before, self.append('one'))
        self.revoke(['one'])
        self.append('one', status=409)

    def test_dependency_and_parallel_ingestion(self):
        import psycopg
        generated = {'kind': 'message', 'stage': 'generated', 'text': 'Hello'}
        target = self.append('answer', data=generated)['source']
        shown = self.append('shown', data={'kind': 'delivery', 'confirmed': 'shown',
                                           'prefix_chars': 3, 'target': target})['source']
        self.revoke(['answer'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            write = pool.submit(self.append, 'racing', status=(200, 409))
            revoke = pool.submit(self.revoke, ['racing'], 'race')
            write.result()
            revoke.result()
        self.append('racing', status=409)
        with psycopg.connect(DSN) as db:
            rows = db.execute("""SELECT service_id FROM memory_event_sources
                                 WHERE session_id=%s AND revoked_at IS NOT NULL""",
                              (self.session['session_id'],)).fetchall()
            self.assertTrue({target['id'], shown['id']}.issubset({row[0] for row in rows}))
            self.assertIsNone(db.execute("""SELECT 1 FROM memory_event_sources
                                            WHERE session_id=%s AND revoked_at IS NULL""",
                                         (self.session['session_id'],)).fetchone())
