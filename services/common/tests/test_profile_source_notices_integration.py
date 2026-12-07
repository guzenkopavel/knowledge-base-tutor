from hashlib import sha256
from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.register_projection import register_projection


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class SourceNoticeTest(unittest.TestCase):
    def test_scoped_idempotent_out_of_order_and_independent_sources(self):
        import psycopg
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app in ('source-notice-a', 'source-notice-b'):
                token = app + '-notifier'
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                              'credential': {'sha256': sha256(token.encode()).hexdigest(), 'principal': 'notifier',
                                             'permissions': ['memory.invalidate', 'profile.project'], 'tenants': ['studio']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'notifier', 'user': 'u7'})
                register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'notifier', 'user': 'u7',
                    'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None,
                    'branch': 'main', 'allow_initiative': False})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def send(app, event, key, expected=None):
            headers = {'Authorization': 'Bearer ' + app + '-notifier', 'Idempotency-Key': key}
            if expected:
                headers.update({'X-Expected-App': expected, 'X-Expected-Tenant': 'studio'})
            return client.post('/v1/internal/source-changes', headers=headers, json=event)
        event = {'event_id': 'e2', 'user': 'u7', 'source_id': 's1', 'source_revision': 2,
                 'source_epoch': 8, 'action': 'forgotten'}
        now = datetime.now(timezone.utc).isoformat()
        view = {'read_id': 'initial', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira',
                'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
                'as_of': now, 'known_at': now, 'mode': 'live'}
        view_headers = {'Authorization': 'Bearer source-notice-a-notifier'}
        snapshot = client.post('/v1/users/u7/views', headers=view_headers, json=view)
        self.assertEqual(snapshot.status_code, 200, snapshot.text)
        self.assertEqual(send('source-notice-b', event, 'key', 'source-notice-a').status_code, 403)
        first = send('source-notice-a', event, 'key', 'source-notice-a')
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), {'event_id': 'e2', 'state': 'applied', 'profile_version': 1})
        stale = client.post('/v1/users/u7/views', headers=view_headers,
                            json=view | {'profile_snapshot': snapshot.json()['profile_snapshot']})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'stale_context'))
        self.assertEqual(send('source-notice-a', event, 'key').json(), first.json())
        self.assertEqual(send('source-notice-a', event, 'other').json()['state'], 'duplicate')
        with psycopg.connect(dsn) as db:
            db.execute("""UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '25 hours'
                WHERE app_id='source-notice-a' AND intention_key='key'""")
        self.assertEqual(send('source-notice-a', event, 'key').json(),
                         {'event_id': 'e2', 'state': 'duplicate', 'profile_version': 1})
        conflict = dict(event, action='corrected')
        self.assertEqual(send('source-notice-a', conflict, 'other-key').status_code, 409)
        old = dict(event, event_id='e1', source_revision=1, source_epoch=7)
        self.assertEqual(send('source-notice-a', old, 'old').json()['profile_version'], 2)
        other = dict(event, event_id='e3', source_id='s2', source_epoch=1, source_revision=1)
        self.assertEqual(send('source-notice-a', other, 'third').json()['profile_version'], 3)
        self.assertEqual(send('source-notice-b', event, 'key').json()['profile_version'], 1)
        access_view = view | {'read_id': 'before-access'}
        access_snapshot = client.post('/v1/users/u7/views', headers=view_headers, json=access_view)
        self.assertEqual(access_snapshot.status_code, 200, access_snapshot.text)
        access = dict(event, event_id='access-change', source_id='s3', source_revision=9,
                      source_epoch=99, action='access_changed')
        self.assertEqual(send('source-notice-a', access, 'access').json()['profile_version'], 4)
        stale_access = client.post('/v1/users/u7/views', headers=view_headers,
            json=access_view | {'profile_snapshot': access_snapshot.json()['profile_snapshot']})
        self.assertEqual((stale_access.status_code, stale_access.json()['code']), (409, 'stale_context'))
        self.assertEqual(send('source-notice-a', access, 'access').json()['profile_version'], 4)
        access_existing = dict(access, event_id='access-existing', source_id='s1')
        self.assertEqual(send('source-notice-a', access_existing, 'access-existing').json()['profile_version'], 5)
        with psycopg.connect(dsn) as db:
            barriers = db.execute("""SELECT app_id,source_id,source_epoch,source_revision
                FROM user_profile_source_barriers WHERE app_id LIKE 'source-notice-%'
                ORDER BY app_id,source_id""").fetchall()
            self.assertEqual(barriers, [('source-notice-a', 's1', 8, 2),
                                        ('source-notice-a', 's2', 1, 1),
                                        ('source-notice-b', 's1', 8, 2)])
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_outbox WHERE app_id='source-notice-a'").fetchone()[0], 5)
