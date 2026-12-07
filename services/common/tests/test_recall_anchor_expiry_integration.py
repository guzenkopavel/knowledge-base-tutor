from datetime import datetime, timedelta, timezone
import hashlib
import os
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class RecallAnchorExpiryTest(unittest.TestCase):
    def test_anchor_expiring_during_each_recall_branch_is_rejected(self):
        import psycopg
        port = os.environ['TEST_PG_PORT']
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        token = 'recall-expiry-test'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard']},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'memory.search', 'memory.context'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend',
                'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token}
        opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key': 'open'}, json={
            'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}})
        self.assertEqual(opened.status_code, 200, opened.text)
        path = '/v1/sessions/' + opened.json()['session_id']
        now = datetime.now(timezone.utc)
        views = [({'mode': 'at', 'valid_at': now.isoformat()}, None),
                 ({'mode': 'between', 'from': (now-timedelta(days=1)).isoformat(), 'before': now.isoformat()}, None),
                 ({'mode': 'live'}, {'kinds': ['stated_fact']}),
                 ({'mode': 'changes', 'since_version': 0}, None)]
        for index, (view, filters) in enumerate(views):
            with self.subTest(view=view):
                turn = f'turn-{index}'
                context = client.post(path + '/context', headers=headers, json={
                    'purpose': 'direct_answer', 'turn_id': turn, 'view': view,
                    'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
                self.assertEqual(context.status_code, 200, context.text)
                packet = context.json()['packet_id']
                with psycopg.connect(dsn) as db:
                    db.execute("UPDATE memory_context_packets SET expires_at=clock_timestamp()+interval '30 seconds' WHERE packet_id=%s", (packet,))
                def delayed(*args, **kwargs):
                    time.sleep(1.4)
                    if view['mode'] == 'changes':
                        return [], None, args[7]
                    return []
                target = 'services.memory.changes.changes_page' if view['mode'] == 'changes' else 'services.memory.temporal_records.temporal_hits'
                request = {'lookup': {'query': 'test'}, 'purpose': 'direct_answer',
                           'turn_id': turn, 'view': view, 'anchor_packet_id': packet}
                if filters:
                    request['filters'] = filters
                valid = client.post(path + '/recall', headers=headers, json=request)
                self.assertEqual(valid.status_code, 200, valid.text)
                with psycopg.connect(dsn) as db:
                    db.execute("UPDATE memory_context_packets SET expires_at=clock_timestamp()+interval '1 second' WHERE packet_id=%s", (packet,))
                with patch(target, side_effect=delayed):
                    result = client.post(path + '/recall', headers=headers, json=request)
                self.assertEqual((result.status_code, result.json().get('code')), (409, 'stale_context'), result.text)
