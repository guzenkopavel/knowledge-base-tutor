"""Personal contact preparation must be retryable without restoring deleted rights."""
from concurrent.futures import ThreadPoolExecutor
import hashlib

from services.common.register import register
from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture


class PersonalContactTest(MemoryEventFixture):
    def test_isolated_idempotent_creation_and_no_regrant(self):
        import psycopg
        policy = {'enabled': True, 'tenants': ['test'], 'personas': ['character', 'other'],
                  'target_principal': 'backend', 'agent': 'app'}
        config = {'memory_mode': 'standard', 'profile_integration': False,
                  'allowed_memory_policies': ['standard', 'read-previous', 'off'],
                  'personal_contact_provision': policy}
        with psycopg.connect(DSN) as db:
            register(db, {'app_id': self.token, 'config_revision': 2, 'tenants': ['test'], 'config': config,
                'credential': {'sha256': hashlib.sha256((self.token+'-provision').encode()).hexdigest(),
                    'principal': 'provisioner', 'permissions': ['memory.contact.provision'], 'tenants': ['test']}})
        body = {'tenant': 'test', 'user': 'new-user', 'persona': 'character', 'relation': 'new-pair'}
        path = '/personal-contacts'
        self.post(path, body, 'denied', 403)  # The ordinary voice credential cannot provision.
        self.post(path, body | {'tenant': 'foreign'}, 'wrong-tenant', 403, '-provision')
        self.post(path, body | {'persona': 'unapproved'}, 'wrong-persona', 403, '-provision')
        # Do not adopt a contact created previously by an operator.
        self.post(path, body | {'user': 'user', 'relation': 'pair'}, 'old-contact', 403, '-provision')
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.post, path, body, 'create-'+str(i), 200, '-provision') for i in range(2)]
            results = [future.result() for future in futures]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], {'user': 'new-user', 'persona': 'character', 'relation': 'new-pair',
                                      'channel': 'web', 'audience': 'private'})
        self.assertEqual(self.post(path, body, 'create-0', 200, '-provision'), results[0])
        self.post(path, body | {'relation': 'different'}, 'create-0', 409, '-provision')
        self.post(path, body | {'relation': 'different'}, 'different-key', 403, '-provision')
        self.post(path, body | {'persona': 'other', 'relation': 'other-pair'}, 'other', 200, '-provision')
        self.post('/sessions', {'client_session': 'new-call', 'select': {
            'user': 'new-user', 'persona': 'character', 'channel': 'web', 'audience': 'private'}}, 'new-open')
        with psycopg.connect(DSN) as db:
            count = db.execute('SELECT count(*) FROM memory_personal_contacts WHERE app_id=%s AND user_id=%s',
                               (self.token, 'new-user')).fetchone()[0]
            self.assertEqual(count, 2)
            db.execute('''DELETE FROM memory_scope_grants WHERE app_id=%s AND tenant_id='test'
              AND principal='backend' AND user_id='new-user' AND persona_id='character' ''', (self.token,))
        self.restart()
        self.post(path, body, 'create-0', 403, '-provision')
        self.post(path, body, 'another-attempt', 403, '-provision')
        self.post('/sessions', {'client_session': 'new-call', 'select': {
            'user': 'new-user', 'persona': 'character', 'channel': 'web', 'audience': 'private'}}, 'new-open', 403)
