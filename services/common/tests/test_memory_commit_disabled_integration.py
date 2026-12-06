"""The Memory API must reject writes atomically if commit tracking is off."""
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class DisabledCommitTrackingTest(unittest.TestCase):
    def test_no_acknowledged_or_partial_memory_write_and_independent_profile(self):
        import psycopg
        port = os.environ['TEST_PG_PORT']
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        profile_dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        token = 'tracking-disabled'
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT current_setting('track_commit_timestamp')").fetchone()[0], 'off')
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'event.write', 'memory.write_explicit'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with psycopg.connect(profile_dsn) as db:
            migrate(db, 'user-profile')
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            memory = TestClient(create_app())
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': profile_dsn}):
            profile = TestClient(create_app())
        self.assertEqual(memory.get('/health/live').status_code, 200)
        self.assertEqual(memory.get('/health/ready').status_code, 503)
        self.assertEqual(profile.get('/health/ready').status_code, 200)
        headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'open'}
        opened = memory.post('/v1/sessions', headers=headers, json={'client_session': 'chat',
            'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}})
        self.assertEqual(opened.status_code, 200, opened.text)
        session = opened.json()
        now = datetime.now(timezone.utc).isoformat()
        path = '/v1/sessions/' + session['session_id']
        fact = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
            'fact': {'field': 'colour', 'kind': 'stated_fact', 'value': 'violet'}, 'basis': {'inline': {
            'id': 'colour', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
            'modality': 'text', 'text': 'violet'}}}
        event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'event',
            'turn_id': 'turn', 'source_id': 'message', 'source_rev': 1, 'speaker': 'u7', 'role': 'user',
            'origin': 'conversation', 'at': now, 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'hello'}}}
        self.assertEqual(memory.post(path + '/commands', headers=headers | {'Idempotency-Key': 'fact'}, json=fact).status_code, 503)
        self.assertEqual(memory.post(path + '/events', headers=headers | {'Idempotency-Key': 'event'}, json=event).status_code, 503)
        with psycopg.connect(dsn) as db:
            for table in ('memory_records', 'memory_record_revisions', 'memory_event_sources',
                          'memory_event_revisions', 'memory_outbox', 'memory_commit_ledger'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0, table)
            self.assertEqual(db.execute('SELECT version FROM memory_subject_versions WHERE app_id=%s', (token,)).fetchone()[0], 0)
