import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register, revoke

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class ProfileDictionaryTest(unittest.TestCase):
    def test_application_dictionary_revisions_and_permissions(self):
        import psycopg
        from services.user_profile.publish_dictionary import publish_dictionary

        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app, permissions in [('dictionary-a', ['profile.dictionary']), ('dictionary-b', ['profile.dictionary']),
                                     ('dictionary-no-access', [])]:
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': permissions, 'tenants': ['studio']}})
            fields = [{'field': 'test.custom', 'value_type': 'boolean', 'allowed_values': [],
                       'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}]
            manifest = {'app_id': 'dictionary-a', 'expected_revision': 1, 'fields': fields}
            self.assertEqual(publish_dictionary(db, manifest), 2)
            self.assertEqual(publish_dictionary(db, manifest | {'expected_revision': 2}), 2)
            with self.assertRaises(ValueError):
                publish_dictionary(db, manifest)
            with self.assertRaisesRegex(ValueError, 'duplicate dictionary field'):
                publish_dictionary(db, manifest | {'expected_revision': 2, 'fields': fields + fields})
            self.assertEqual(db.execute('SELECT revision, is_current FROM profile_dictionary_revisions WHERE app_id=%s ORDER BY revision',
                                        ('dictionary-a',)).fetchall(), [(1, False), (2, True)])
            with self.assertRaises(ValueError):
                publish_dictionary(db, manifest | {'expected_revision': 2, 'fields': [fields[0] | {'allowed_values': ['yes']}]})
            with self.assertRaises(psycopg.Error), db.transaction():
                db.execute("UPDATE profile_dictionary_revisions SET fields='[]'::jsonb WHERE app_id='dictionary-a' AND revision=1")
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        def get(token, suffix=''):
            return client.get('/v1/dictionary' + suffix, headers={'Authorization': 'Bearer ' + token})
        self.assertEqual(get('dictionary-a').json(), {'dictionary_revision': 2, 'fields': fields})
        old = get('dictionary-a', '?revision=1')
        self.assertEqual(old.status_code, 200, old.text)
        self.assertIn('music.instrument', [item['field'] for item in old.json()['fields']])
        names = {item['field'] for item in old.json()['fields']}
        self.assertTrue({'human.goal', 'human.current_state', 'human.boundary',
                         'human.feedback_style', 'human.personality_observation', 'human.explanation'} <= names)
        self.assertTrue(all(not item['accept_hypothesis'] and item['action_axis'] is None
                            for item in old.json()['fields'] if item['field'] == 'human.personality_observation'))
        self.assertEqual(get('dictionary-b').json()['dictionary_revision'], 1)
        scoped = lambda token, app, tenant: client.get('/v1/internal/dictionary', headers={
            'Authorization': 'Bearer ' + token, 'X-Expected-App': app, 'X-Expected-Tenant': tenant})
        response = scoped('dictionary-a', 'dictionary-a', 'studio')
        self.assertEqual(response.json(), {'app_id': 'dictionary-a', 'tenant_id': 'studio',
                                           'dictionary_revision': 2, 'fields': fields})
        self.assertEqual(scoped('dictionary-b', 'dictionary-a', 'studio').status_code, 403)
        self.assertEqual(scoped('dictionary-a', 'dictionary-a', 'wrong').status_code, 403)
        self.assertEqual(scoped('dictionary-no-access', 'dictionary-no-access', 'studio').status_code, 403)
        self.assertEqual(client.get('/v1/internal/dictionary', headers={'Authorization': 'Bearer dictionary-a'}).status_code, 400)
        self.assertEqual(get('dictionary-b', '?revision=2').status_code, 404)
        self.assertEqual(get('dictionary-a', '?revision=0').status_code, 400)
        self.assertEqual(get('dictionary-no-access').status_code, 403)
        self.assertEqual(get('invalid').status_code, 401)
        with psycopg.connect(dsn) as db:
            revoke(db, hashlib.sha256(b'dictionary-a').hexdigest())
        self.assertEqual(get('dictionary-a').status_code, 401)

    def test_dictionary_upgrade_preserves_old_and_custom_revisions(self):
        import psycopg

        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        migrations = Path(__file__).resolve().parents[2] / 'user-profile' / 'migrations'
        with psycopg.connect(dsn) as db, db.transaction():
            db.execute('CREATE SCHEMA dictionary_upgrade_test')
            db.execute('SET LOCAL search_path TO dictionary_upgrade_test')
            db.execute('CREATE TABLE applications (app_id text PRIMARY KEY)')
            db.execute((migrations / '0002_dictionary.sql').read_text())
            db.execute("INSERT INTO applications VALUES ('baseline'), ('custom')")
            db.execute("UPDATE profile_dictionary_revisions SET is_current=false WHERE app_id='custom'")
            db.execute("INSERT INTO profile_dictionary_revisions VALUES ('custom', 2, '[]', true)")
            db.execute((migrations / '0009_dictionary_dimensions.sql').read_text())
            rows = db.execute('SELECT app_id, revision, fields, is_current FROM profile_dictionary_revisions ORDER BY app_id,revision').fetchall()
            self.assertEqual([(r[0], r[1], r[3]) for r in rows],
                             [('baseline', 1, False), ('baseline', 2, True), ('custom', 1, False), ('custom', 2, True)])
            self.assertNotIn('human.goal', {f['field'] for f in rows[0][2]})
            self.assertIn('human.goal', {f['field'] for f in rows[1][2]})
            self.assertEqual(rows[3][2], [])
            db.execute("INSERT INTO applications VALUES ('new')")
            fresh = db.execute("SELECT fields FROM profile_dictionary_revisions WHERE app_id='new' AND revision=1").fetchone()[0]
            self.assertEqual(fresh, rows[1][2])
            db.execute((migrations / '0010_explanation_preference.sql').read_text())
            upgraded = db.execute("SELECT revision,fields FROM profile_dictionary_revisions WHERE app_id='baseline' AND is_current").fetchone()
            self.assertEqual(upgraded[0], 3)
            self.assertIn('human.explanation', {field['field'] for field in upgraded[1]})
            self.assertEqual(db.execute("SELECT revision,fields FROM profile_dictionary_revisions WHERE app_id='custom' AND is_current").fetchone(), (2, []))
            db.execute("INSERT INTO applications VALUES ('new-after-upgrade')")
            current = db.execute("SELECT fields FROM profile_dictionary_revisions WHERE app_id='new-after-upgrade' AND is_current").fetchone()[0]
            self.assertEqual(current,upgraded[1])
            db.execute('DROP SCHEMA dictionary_upgrade_test CASCADE')
