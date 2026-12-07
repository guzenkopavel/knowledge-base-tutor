import hashlib
from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class ProfileClaimsTest(unittest.TestCase):
    def test_setting_claims_scope_disagreement_and_version_bound_pages(self):
        import psycopg
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app in ('claims-a', 'claims-b'):
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': ['profile.erase', 'profile.manage', 'profile.write'], 'tenants': ['studio']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        url = '/v1/users/u7/claims'
        def headers(token, key=None):
            result = {'Authorization': 'Bearer ' + token}
            if key:
                result['Idempotency-Key'] = key
            return result
        def add(token, command, key):
            return client.post(url, headers=headers(token, key), json=command)
        def body(version, value, form='f1', field='music.instrument', qualifier=None):
            claim = {'fact': {'field': field, 'value': value, 'kind': 'stated_fact'},
                     'basis': {'type': 'setting', 'form_id': form}}
            if qualifier is not None:
                claim['qualifier'] = qualifier
            return {'expected_profile_version': version, 'input': claim}
        first = add('claims-a', body(0, 'альт'), 'same-key')
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()['state'], 'active')
        self.assertEqual(add('claims-a', body(0, 'альт'), 'same-key').json(), first.json())
        self.assertEqual(add('claims-a', body(0, 'скрипка'), 'same-key').json()['code'], 'idempotency_conflict')
        self.assertEqual(add('claims-a', body(0, 'скрипка'), 'stale').json()['code'], 'version_conflict')
        self.assertEqual(add('claims-b', body(0, 'пианино'), 'same-key').status_code, 201)
        self.assertEqual(add('claims-a', body(1, True), 'wrong-type').json()['code'], 'invalid_value')
        self.assertEqual(add('claims-a', body(1, 'x', field='not.registered'), 'unknown').json()['code'], 'invalid_value')
        invalid_external = body(1, 'x')
        invalid_external['input']['basis'] = {'type': 'memory', 'proofs': ['unverified']}
        self.assertEqual(add('claims-a', invalid_external, 'unverified').status_code, 503)
        second = add('claims-a', body(1, 'скрипка', 'f2'), 'second')
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()['state'], 'disputed')
        page = client.get(url, headers=headers('claims-a'), params={'limit': 1}).json()
        self.assertEqual(page['items'][0]['state'], 'disputed')
        self.assertEqual(page['items'][0]['revision'], 2)
        cursor = page['next_cursor']
        page2 = client.get(url, headers=headers('claims-a'), params={'limit': 1, 'cursor': cursor}).json()
        self.assertEqual(page2['items'][0]['fact']['value'], 'скрипка')
        self.assertEqual(page2['items'][0]['revised_at'], second.json()['revised_at'])
        self.assertEqual(page2['items'][0]['changed_version'], second.json()['profile_version'])
        from services.user_profile.commit_clock import CommitTimeUnavailable
        with patch('services.user_profile.commit_clock.persist_revision',side_effect=CommitTimeUnavailable()):
            legacy=client.get(url,headers=headers('claims-a'),params={'limit':1})
        self.assertEqual(legacy.status_code,200,legacy.text)
        self.assertNotIn('revised_at',legacy.json()['items'][0])
        self.assertEqual(client.get(url, headers=headers('claims-b'), params={'limit': 1, 'cursor': cursor}).json()['code'], 'stale_context')
        cutoff=datetime.now(timezone.utc).isoformat()
        third = add('claims-a', body(2, 'фортепиано', 'f3', qualifier={'domain': 'hobby'}), 'third')
        self.assertEqual(third.status_code, 201, third.text)
        self.assertEqual(third.json()['state'], 'active')
        historic=client.get(url,headers=headers('claims-a'),params={'limit':1,'known_at':cutoff})
        self.assertEqual(historic.status_code,200,historic.text)
        historic_cursor=historic.json()['next_cursor']
        self.assertIsNotNone(historic_cursor)
        self.assertEqual(client.get(url,headers=headers('claims-a'),params={
            'limit':1,'known_at':cutoff,'cursor':historic_cursor}).status_code,200)
        self.assertEqual(client.get(url,headers=headers('claims-a'),params={
            'limit':1,'cursor':historic_cursor}).status_code,409)
        future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        self.assertEqual(client.get(url,headers=headers('claims-a'),params={'known_at':future}).status_code,422)
        self.assertEqual(client.get(url, headers=headers('claims-a'), params={'limit': 1, 'cursor': cursor}).json()['code'], 'stale_context')
        changes = url + '/' + second.json()['claim_id'] + '/changes'
        replace = {'action': 'replace', 'expected_profile_version': 3, 'expected_revision': 1,
                   'input': body(0, 'альт', 'f4')['input']}
        fixed = client.post(changes, headers=headers('claims-a', 'replace'), json=replace)
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual((fixed.json()['profile_version'], fixed.json()['revision'], fixed.json()['state']), (4, 2, 'active'))
        historic_after_edit=client.get(url,headers=headers('claims-a'),params={'known_at':cutoff})
        self.assertEqual(historic_after_edit.status_code,200,historic_after_edit.text)
        self.assertNotIn(second.json()['claim_id'],[item['claim_id'] for item in historic_after_edit.json()['items']])
        self.assertEqual(client.post(changes, headers=headers('claims-a', 'replace'), json=replace).json(), fixed.json())
        self.assertEqual(client.post(changes, headers=headers('claims-a', 'stale-change'), json=replace).json()['code'], 'version_conflict')
        active = client.get(url, headers=headers('claims-a'), params={'state': 'active'}).json()['items']
        self.assertEqual(len(active), 3)
        self.assertEqual(next(item['revised_at'] for item in active if item['claim_id']==second.json()['claim_id']),
                         fixed.json()['revised_at'])
        self.assertEqual(next(item['changed_version'] for item in active if item['claim_id']==second.json()['claim_id']),
                         fixed.json()['profile_version'])
        self.assertEqual([item['revision'] for item in active if item['claim_id'] == first.json()['claim_id']], [3])
        forget = {'action': 'forget', 'expected_profile_version': 4, 'expected_revision': 2}
        removed = client.post(changes, headers=headers('claims-a', 'forget'), json=forget)
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()['state'], 'forgotten')
        self.assertNotIn(second.json()['claim_id'], [item['claim_id'] for item in client.get(url, headers=headers('claims-a')).json()['items']])
        self.assertEqual(add('claims-a', body(5, 'скрипка', 'f2'), 'old-form').json()['code'], 'invalid_value')
        self.assertEqual(add('claims-a', body(5, 'альт', 'f4'), 'forgotten-form').json()['code'], 'invalid_value')
        self.assertEqual(client.post(changes, headers=headers('claims-b', 'foreign'), json=forget).status_code, 404)
        first_changes = url + '/' + first.json()['claim_id'] + '/changes'
        allow = {'action': 'set_mention', 'expected_profile_version': 5, 'expected_revision': 3, 'initiative': 'allow'}
        enabled = client.post(first_changes, headers=headers('claims-a', 'allow'), json=allow)
        self.assertEqual(enabled.status_code, 200, enabled.text)
        current = client.get(url, headers=headers('claims-a')).json()['items']
        self.assertEqual([item['initiative'] for item in current if item['claim_id'] == first.json()['claim_id']], ['allow'])
        deny = allow | {'expected_profile_version': 6, 'expected_revision': 4, 'initiative': 'deny'}
        self.assertEqual(client.post(first_changes, headers=headers('claims-a', 'deny'), json=deny).status_code, 200)
        self.assertEqual([item['initiative'] for item in client.get(url, headers=headers('claims-a')).json()['items']
                          if item['claim_id'] == first.json()['claim_id']], ['deny'])
        cursor_before_erasure = client.get(url, headers=headers('claims-a'), params={'limit': 1}).json()['next_cursor']
        self.assertIsNotNone(cursor_before_erasure)
        erase_url = '/v1/users/u7/erasure'
        erase = {'expected_profile_version': 7}
        erased = client.post(erase_url, headers=headers('claims-a', 'erase'), json=erase)
        self.assertEqual(erased.status_code, 200, erased.text)
        self.assertEqual((erased.json()['profile_version'], erased.json()['state']), (8, 'erased'))
        self.assertEqual(client.post(erase_url, headers=headers('claims-a', 'erase'), json=erase).json(), erased.json())
        self.assertEqual(client.get(url, headers=headers('claims-a')).json()['items'], [])
        self.assertEqual(client.get(url, headers=headers('claims-a'),
            params={'limit': 1, 'cursor': cursor_before_erasure}).json()['code'], 'stale_context')
        self.assertEqual(client.get('/v1/users/u7/access', headers=headers('claims-a')).json()['access'],
                         {'readers': {'mode': 'allowlist', 'personas': []}, 'allow_group': False, 'excluded_fields': []})
        self.assertEqual(add('claims-a', body(8, 'альт', 'f1'), 'replay-after-erasure').json()['code'], 'invalid_value')
        fresh = add('claims-a', body(8, 'виолончель', 'fresh-form'), 'fresh-after-erasure')
        self.assertEqual(fresh.status_code, 201, fresh.text)
        self.assertEqual(client.get('/v1/users/u7/access', headers=headers('claims-a')).json()['access']['readers'],
                         {'mode': 'allowlist', 'personas': []})
        all_b = client.get(url, headers=headers('claims-b')).json()
        self.assertEqual([item['fact']['value'] for item in all_b['items']], ['пианино'])
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_outbox WHERE app_id='claims-a'").fetchone()[0], 9)
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_form_basis WHERE app_id='claims-a' AND revoked AND claim_id IS NULL").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id) WHERE c.app_id='claims-a'").fetchone()[0], 1)

    def test_delegated_service_cannot_confirm_owner_hypothesis(self):
        import psycopg
        from services.user_profile.publish_dictionary import publish_dictionary
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        name = 'confirm-delegation'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': name, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(name.encode()).hexdigest(), 'principal': 'backend',
                'permissions': ['profile.manage', 'profile.write', 'profile.delegate', 'profile.confirm'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
            publish_dictionary(db, {'app_id': name, 'expected_revision': 1, 'fields': [{
                'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + name, 'Idempotency-Key': 'candidate'}
        created = client.post('/v1/users/u/claims', headers=headers, json={'expected_profile_version': 0,
            'input': {'fact': {'field': 'music.instrument', 'kind': 'hypothesis', 'value': 'viola'},
                      'basis': {'type': 'setting', 'form_id': 'f'}}})
        self.assertEqual(created.status_code, 201, created.text)
        claim = created.json()['claim_id']
        command = {'action': 'confirm', 'expected_profile_version': 1, 'expected_revision': 1}
        # Management access alone must not turn a technical client into an
        # attestor of the owner's explicit confirmation.
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE credentials SET permissions=array_remove(permissions,'profile.confirm') WHERE app_id=%s", (name,))
        denied = client.post('/v1/users/u/claims/' + claim + '/changes',
                             headers=headers | {'Idempotency-Key': 'not-owner'}, json=command)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(client.get('/v1/users/u/claims', headers=headers).json()['items'][0]['state'], 'candidate')
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE credentials SET permissions=array_append(permissions,'profile.confirm') WHERE app_id=%s", (name,))
        rejected = client.post('/v1/internal/users/u/delegated-claims/' + claim + '/changes',
            headers=headers | {'Idempotency-Key': 'confirm', 'X-Expected-App': name, 'X-Expected-Tenant': 'studio',
                               'X-Profile-Delegation': 'durable-v1'}, json=command)
        self.assertEqual(rejected.status_code, 403, rejected.text)
        listing = client.get('/v1/users/u/claims', headers=headers)
        self.assertEqual(listing.json()['items'][0]['state'], 'candidate')
        confirmed = client.post('/v1/users/u/claims/' + claim + '/changes',
                                headers=headers | {'Idempotency-Key': 'owner-confirm'}, json=command)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()['state'], 'active')
