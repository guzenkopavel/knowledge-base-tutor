"""The new pair projection cannot broaden the legacy delegated-profile boundary."""
import hashlib
from unittest.mock import patch

from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture
from services.common.register import register


class PersonalAddressTest(MemoryEventFixture):
    def test_explicit_delegated_projection_requires_policy_and_all_permissions(self):
        import psycopg
        event = self.append('address-source')
        self.post(self.path+'/commands', {
            'op': 'remember', 'area': 'relation', 'write_ref': self.session['write_ref'],
            'basis': {'refs': [event['source']]},
            'fact': {'field': 'address', 'value': 'formal', 'kind': 'stated_preference'},
        }, 'remember-address')
        body = dict(turn_id='turn', min_version=self.session['stamp']['version'],
                    policy_epoch=self.session['stamp']['policy_epoch'], branch_rev=self.session['stamp']['branch_rev'])
        personal = self.path+'/personal-address-preference'
        self.post(personal, body, 'denied', 403)
        config = {'memory_mode': 'standard', 'profile_integration': True, 'personal_pair_address_v1': True,
                  'allowed_memory_policies': ['standard', 'read-previous', 'off']}
        with psycopg.connect(DSN) as db:
            register(db, {'app_id': self.token, 'config_revision': 2, 'tenants': ['test'], 'config': config,
                'credential': {'sha256': hashlib.sha256((self.token+'-personal').encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'session.read', 'memory.context',
                        'context.read', 'memory.pair_address'], 'tenants': ['test']}})
            register(db, {'app_id': self.token, 'config_revision': 2, 'tenants': ['test'], 'config': config,
                'credential': {'sha256': hashlib.sha256((self.token+'-limited').encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'memory.pair_address'], 'tenants': ['test']}})
        # The old endpoint still rejects delegated profile mode; the new one has a separate grant.
        self.post(self.path+'/address-preference', body, 'old', 403, '-personal')
        self.post(personal, body, 'old-key', 403)
        self.post(personal, body, 'limited', 403, '-limited')
        self.post(personal, body | {'branch_rev': 999}, 'stale', 409, '-personal')
        with patch('services.memory.contact.previous_contact', side_effect=AssertionError), \
             patch('services.memory.context._tail_hits', side_effect=AssertionError):
            result = self.post(personal, body, 'read', 200, '-personal')
        self.assertEqual(result['address'], 'formal')
        self.assertEqual(set(result), {'session_id', 'turn_id', 'stamp', 'expires_at', 'address'})
        with psycopg.connect(DSN) as db:
            db.execute("UPDATE applications SET config=jsonb_set(config,'{personal_pair_address_v1}','false'), "
                       "config_revision=config_revision+1 WHERE app_id=%s", (self.token,))
        self.post(personal, body, 'disabled', 403, '-personal')
