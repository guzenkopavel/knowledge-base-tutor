import hashlib
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.imports import provision, revoke
from services.user_profile.register_projection import register_projection

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class ProfileImportTest(unittest.TestCase):
    def test_group_projection_requires_source_and_user_permission(self):
        import psycopg
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        name = 'import-audience'
        def item(field, value, item_id):
            return {'fact': {'field': field, 'value': value, 'kind': 'stated_fact'},
                    'basis': {'type': 'import', 'import_id': 'source', 'item_id': item_id, 'source_revision': 1}}
        private = item('music.instrument', 'гитара', 'private')
        shared = item('human.interest', 'джаз', 'shared')
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': name, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(name.encode()).hexdigest(), 'principal': 'backend',
                    'permissions': ['profile.write', 'profile.import', 'profile.manage', 'profile.project', 'profile.confirm'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
            for audience in ('private', 'group'):
                register_projection(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': audience, 'scene': None,
                    'branch': 'main', 'allow_initiative': False})
            manifest = {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7', 'input': private}
            provision(db, manifest)
            with self.assertRaises(ValueError):
                provision(db, manifest | {'allow_group': True})
            provision(db, manifest | {'input': shared, 'allow_group': True})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + name}
        for index, input_ in enumerate((private, shared)):
            response = client.post('/v1/users/u7/claims', headers=headers | {'Idempotency-Key': f'claim-{index}'},
                json={'expected_profile_version': index, 'input': input_})
            self.assertEqual(response.status_code, 201, response.text)
        access = {'readers': {'mode': 'product_policy'}, 'allow_group': True, 'excluded_fields': []}
        response = client.put('/v1/users/u7/access', headers=headers | {'Idempotency-Key': 'allow-group'},
                              json={'expected_profile_version': 2, 'access': access})
        self.assertEqual(response.status_code, 200, response.text)
        now = datetime.now(timezone.utc).isoformat()
        def view(audience, read_id, **extra):
            return client.post('/v1/users/u7/views', headers=headers, json={'read_id': read_id,
                'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira', 'relation': 'r1', 'channel': 'web',
                          'audience': audience, 'scene': None, 'branch': 'main'},
                'as_of': now, 'known_at': now, 'mode': 'live'} | extra)
        direct = view('private', 'direct')
        self.assertEqual(direct.status_code, 200, direct.text)
        self.assertEqual({feature['value'] for feature in direct.json()['features']}, {'гитара', 'джаз'})
        group = view('group', 'group')
        self.assertEqual(group.status_code, 200, group.text)
        self.assertEqual([feature['value'] for feature in group.json()['features']], ['джаз'])
        response = client.put('/v1/users/u7/access', headers=headers | {'Idempotency-Key': 'deny-group'},
            json={'expected_profile_version': 3, 'access': access | {'allow_group': False}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(view('group', 'group', profile_snapshot=group.json()['profile_snapshot']).status_code, 409)
        self.assertEqual(view('group', 'group-after').json()['features'], [])
        response = client.put('/v1/users/u7/access', headers=headers | {'Idempotency-Key': 'reallow-group'},
                              json={'expected_profile_version': 4, 'access': access})
        self.assertEqual(response.status_code, 200, response.text)
        group = view('group', 'before-product-revoke')
        self.assertEqual([feature['value'] for feature in group.json()['features']], ['джаз'])
        with psycopg.connect(dsn) as db:
            register_projection(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'group', 'scene': None,
                'branch': 'main', 'allow_initiative': False}, revoke=True)
        self.assertEqual(view('group', 'after-product-revoke').status_code, 403)
        self.assertEqual(view('group', 'before-product-revoke', profile_snapshot=group.json()['profile_snapshot']).status_code, 409)
        self.assertEqual({feature['value'] for feature in view('private', 'private-after').json()['features']}, {'гитара', 'джаз'})

    def test_confirmation_is_separate_owner_evidence_and_psychology_is_not_promoted(self):
        import psycopg
        from services.user_profile.publish_dictionary import publish_dictionary
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        name = 'confirm-app'
        item = {'fact': {'field': 'human.interest', 'value': 'джаз', 'kind': 'hypothesis'},
                'basis': {'type': 'import', 'import_id': 'source', 'item_id': 'interest', 'source_revision': 1}}
        psych = {'fact': {'field': 'human.psychotype', 'value': 'нарцисс', 'kind': 'hypothesis'},
                 'basis': {'type': 'import', 'import_id': 'source', 'item_id': 'psych', 'source_revision': 1}}
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': name, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(name.encode()).hexdigest(), 'principal': 'backend',
                    'permissions': ['profile.write', 'profile.import', 'profile.manage', 'profile.project', 'profile.confirm'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
            register_projection(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None,
                'branch': 'main', 'allow_initiative': False})
            fields = db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current', (name,)).fetchone()[0]
            fields = [field | {'accept_hypothesis': True} if field['field'] == 'human.interest' else field for field in fields]
            fields.append({'field': 'human.psychotype', 'value_type': 'string', 'allowed_values': [],
                'purpose': 'preference', 'action_axis': 'length', 'accept_hypothesis': True})
            publish_dictionary(db, {'app_id': name, 'expected_revision': 1, 'fields': fields})
            for input_ in (item, psych):
                provision(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7', 'input': input_})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def headers(key=None):
            return {'Authorization': 'Bearer ' + name} | ({'Idempotency-Key': key} if key else {})
        def add(input_, version, key):
            return client.post('/v1/users/u7/claims', headers=headers(key), json={'expected_profile_version': version, 'input': input_})
        interest = add(item, 0, 'interest')
        self.assertEqual((interest.status_code, interest.json()['state']), (201, 'candidate'))
        psych_response = add(psych, 1, 'psych')
        self.assertEqual((psych_response.status_code, psych_response.json()['state']), (201, 'candidate'))
        def confirm(claim, version, key):
            return client.post('/v1/users/u7/claims/' + claim + '/changes', headers=headers(key),
                json={'action': 'confirm', 'expected_profile_version': version, 'expected_revision': 1})
        blocked = confirm(psych_response.json()['claim_id'], 2, 'psych-confirm')
        self.assertEqual(blocked.status_code, 422, blocked.text)
        confirmed = confirm(interest.json()['claim_id'], 2, 'confirm')
        self.assertEqual((confirmed.status_code, confirmed.json()['state']), (200, 'active'))
        self.assertEqual(confirm(interest.json()['claim_id'], 2, 'confirm').json(), confirmed.json())
        self.assertEqual(confirm(interest.json()['claim_id'], 2, 'stale').status_code, 409)
        with psycopg.connect(dsn) as db:
            rows = db.execute('SELECT fact,basis FROM user_profile_claim_revisions WHERE claim_id=%s ORDER BY revision',
                              (interest.json()['claim_id'],)).fetchall()
            self.assertEqual(rows[0], (item['fact'], item['basis']))
            self.assertEqual(rows[1][0]['kind'], 'stated_preference')
            self.assertEqual(rows[1][1]['type'], 'setting')
            self.assertNotEqual(rows[1][1].get('form_id'), None)
            revoke(db, {'app_id': name, 'tenant': 'studio', 'user': 'u7', 'import_id': 'source',
                        'item_id': 'interest', 'source_revision': 1})
        now = datetime.now(timezone.utc).isoformat()
        view = client.post('/v1/users/u7/views', headers=headers(), json={'read_id': 'after-source-revocation',
            'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira', 'relation': 'r1', 'channel': 'web',
                      'audience': 'private', 'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now, 'mode': 'live'})
        self.assertEqual(view.status_code, 200, view.text)
        self.assertEqual([feature['value'] for feature in view.json()['features']], ['джаз'])
        late = {'fact': {'field': 'human.interest', 'value': 'кино', 'kind': 'hypothesis'},
                'basis': {'type': 'import', 'import_id': 'source', 'item_id': 'late', 'source_revision': 1}}
        with psycopg.connect(dsn) as db:
            provision(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7', 'input': late})
        pending = add(late, 4, 'late')
        self.assertEqual((pending.status_code, pending.json()['state']), (201, 'candidate'))
        with psycopg.connect(dsn) as db:
            revoke(db, {'app_id': name, 'tenant': 'studio', 'user': 'u7', 'import_id': 'source',
                        'item_id': 'late', 'source_revision': 1})
        stale_source = confirm(pending.json()['claim_id'], 6, 'revoked-confirm')
        self.assertEqual(stale_source.status_code, 422, stale_source.text)

    def test_import_is_scoped_bound_to_content_and_cannot_replay_after_erasure(self):
        import psycopg
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        item = {'fact': {'field': 'music.instrument', 'value': 'гитара', 'kind': 'stated_fact'},
                'basis': {'type': 'import', 'import_id': 'source', 'item_id': 'item', 'source_revision': 1}}
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app, permissions in [('import-a', ['profile.write', 'profile.import', 'profile.erase', 'profile.project', 'profile.manage']),
                                     ('import-b', ['profile.write', 'profile.import', 'profile.erase']),
                                     ('import-no-right', ['profile.write'])]:
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': permissions, 'tenants': ['studio']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
            manifest = {'app_id': 'import-a', 'tenant': 'studio', 'principal': 'backend', 'user': 'u7', 'input': item}
            provision(db, manifest)
            provision(db, manifest | {'app_id': 'import-no-right'})
            register_projection(db, {'app_id': 'import-a', 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None,
                'branch': 'main', 'allow_initiative': False})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        url = '/v1/users/u7/claims'
        def add(token, value, version, key):
            return client.post(url, headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key},
                               json={'expected_profile_version': version, 'input': value})
        forged = item | {'fact': item['fact'] | {'value': 'пианино'}}
        self.assertEqual(add('import-a', forged, 0, 'forged').status_code, 422)
        self.assertEqual(add('import-b', item, 0, 'foreign').status_code, 422)
        self.assertEqual(add('import-no-right', item, 0, 'no-right').status_code, 422)
        result = add('import-a', item, 0, 'valid')
        self.assertEqual(result.status_code, 201, result.text)
        now = datetime.now(timezone.utc).isoformat()
        view_request = {
            'read_id': 'import-view', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira',
            'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
            'as_of': now, 'known_at': now, 'mode': 'live'}
        view = client.post('/v1/users/u7/views', headers={'Authorization': 'Bearer import-a'}, json=view_request)
        self.assertEqual(view.status_code, 200, view.text)
        self.assertEqual([(feature['value'], feature['use']) for feature in view.json()['features']], [('гитара', 'on_request')])
        self.assertEqual(add('import-a', item, 1, 'duplicate').status_code, 422)
        conflicting = {'fact': {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'},
                       'basis': {'type': 'setting', 'form_id': 'form1'}}
        self.assertEqual(add('import-a', conflicting, 1, 'conflict').json()['state'], 'disputed')
        before = datetime.now(timezone.utc).isoformat()
        pinned_request = view_request | {'read_id': 'before-revocation', 'as_of': before, 'known_at': before}
        pinned = client.post('/v1/users/u7/views', headers={'Authorization': 'Bearer import-a'}, json=pinned_request)
        self.assertEqual(pinned.status_code, 200, pinned.text)
        with psycopg.connect(dsn) as db:
            revoke(db, {'app_id': 'import-a', 'tenant': 'studio', 'user': 'u7', 'import_id': 'source',
                        'item_id': 'item', 'source_revision': 1})
        stale = client.post('/v1/users/u7/views', headers={'Authorization': 'Bearer import-a'},
                            json=pinned_request | {'profile_snapshot': pinned.json()['profile_snapshot']})
        self.assertEqual(stale.status_code, 409, stale.text)
        after = datetime.now(timezone.utc).isoformat()
        fresh = client.post('/v1/users/u7/views', headers={'Authorization': 'Bearer import-a'},
                            json=view_request | {'read_id': 'after-revocation', 'as_of': after, 'known_at': after})
        self.assertEqual([feature['value'] for feature in fresh.json()['features']], ['альт'])
        owner = client.get(url, headers={'Authorization': 'Bearer import-a'})
        self.assertEqual([(claim['fact']['value'], claim['state']) for claim in owner.json()['items']], [('альт', 'active')])
        erased = client.post('/v1/users/u7/erasure', headers={'Authorization': 'Bearer import-a',
            'Idempotency-Key': 'erase'}, json={'expected_profile_version': 3})
        self.assertEqual(erased.status_code, 200, erased.text)
        self.assertEqual(add('import-a', item, 4, 'replay').status_code, 422)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_import_items WHERE app_id='import-a'").fetchone()[0], 0)
            with self.assertRaises(ValueError):
                provision(db, manifest)
