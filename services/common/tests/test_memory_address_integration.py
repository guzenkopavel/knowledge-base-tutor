"""Exercise the private address projection through authenticated HTTP and PostgreSQL."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture


class MemoryAddressTest(MemoryEventFixture):
    def address(self, status=200, suffix='', **overrides):
        stamp = self.session['stamp']
        body = dict(turn_id='current', min_version=stamp['version'],
                    policy_epoch=stamp['policy_epoch'], branch_rev=stamp['branch_rev'])
        return self.post(self.path+'/address-preference', body | overrides, 'read', status, suffix)

    def state(self, source, value, **extra):
        event = self.append(source)
        return self.post(self.path+'/commands', {
            'op': 'remember', 'area': 'relation', 'write_ref': self.session['write_ref'],
            'basis': {'refs': [event['source']]},
            'fact': dict(field='address', value=value, kind='stated_preference', **extra),
        }, 'remember-'+source)

    def test_pooled_address_rechecks_access_and_releases_connection(self):
        import psycopg
        with patch.dict('os.environ', {'MEMORY_READ_POOL_SIZE': '1'}):
            self.restart()
        with self.client:
            self.assertTrue(hasattr(self.client.app.state, 'address_connect'))
            self.assertIsNone(self.address()['address'])
            self.state('first', 'formal')
            self.address(403, '-foreign')
            self.address(409, branch_rev=999)
            self.assertEqual(self.address()['address'], 'formal')
            self.revoke(['first'])
            self.assertIsNone(self.address()['address'])
            with psycopg.connect(DSN) as db:
                db.execute("UPDATE credentials SET revoked_at=now() WHERE app_id=%s", (self.token,))
            self.address(401)
        self.assertFalse(hasattr(self.client.app.state, 'address_connect'))

    def test_same_as_full_packet_without_history_then_conflict_and_revocation(self):
        self.assertIsNone(self.address()['address'])
        first = self.state('first', 'formal')
        with patch('services.memory.contact.previous_contact', side_effect=AssertionError), \
                patch('services.memory.context._tail_hits', side_effect=AssertionError):
            result = self.address(min_version=first['stamp']['version'])
        self.assertEqual(set(result), {'session_id', 'turn_id', 'stamp', 'expires_at', 'address'})
        self.assertEqual(result['address'], 'formal')
        self.assertEqual(result['session_id'], self.session['session_id'])
        self.assertEqual(result['turn_id'], 'current')
        packet = self.post(self.path+'/context', {'turn_id': 'current', 'purpose': 'direct_answer',
                           'budget': {'tokens': 1024, 'encoding': 'o200k_base'}}, 'packet')
        inputs = self.post(self.path+'/turn-inputs', {'turn_id': 'current', 'packet_id': packet['packet_id']}, 'inputs')
        self.assertEqual(inputs['stamp'], result['stamp'])
        self.assertEqual([i['value'] for i in inputs['inputs'] if i['use'] == 'apply_silently'], [result['address']])
        self.state('second', 'ты')
        self.assertEqual(self.address()['address'], 'conflict')
        self.revoke(['first'])
        self.assertEqual(self.address()['address'], 'familiar')
        self.revoke(['second'], 'second-revoke')
        self.assertIsNone(self.address()['address'])

    def test_revoked_sources_stop_counting_against_the_candidate_limit(self):
        names = ['previous-' + str(i) for i in range(128)]
        for name in names:
            self.state(name, 'familiar')
        self.state('current', 'formal')
        self.address(503)  # No partial decision, even if the first 128 agree.
        for i in range(0, len(names), 32):
            self.revoke(names[i:i+32], 'revoke-' + str(i))
        self.assertEqual(self.address()['address'], 'formal')

    def test_authority_floors_and_denied_reads(self):
        self.address(403, '-writer')
        self.address(403, '-other')
        self.address(403, '-foreign')
        self.address(409, branch_rev=999)
        self.address(409, policy_epoch=999)
        self.address(503, min_version=999)
        self.address(400, min_version=True)
        self.address(400, purpose='initiative')
        self.post(self.path+'/commands', {'op': 'set_policy', 'policy_ref': 'off',
                  'if_version': self.session['stamp']['version']}, 'disable')
        self.address(403)

    def test_future_and_unapproved_preferences_do_not_become_instructions(self):
        self.state('unsupported', 'free text')
        future = datetime.now(timezone.utc) + timedelta(minutes=2)
        self.state('later', 'formal', effective_at=future.isoformat())
        result = self.address()
        self.assertIsNone(result['address'])
        self.assertEqual(datetime.fromisoformat(result['expires_at']), future)

    def test_corrected_source_and_delegated_profile_fail_closed(self):
        import psycopg
        self.state('first', 'formal')
        self.append('first', 2)
        self.assertIsNone(self.address()['address'])
        with psycopg.connect(DSN) as db:
            db.execute("""UPDATE applications SET config=jsonb_set(config,'{profile_integration}','true'),
                           config_revision=config_revision+1 WHERE app_id=%s""", (self.token,))
        self.address(403)

    def test_event_dependent_address_cannot_be_applied_during_append(self):
        trigger = self.append('trigger')
        self.post(self.path+'/commands', {
            'op': 'remember', 'area': 'relation', 'write_ref': self.session['write_ref'],
            'basis': {'refs': [trigger['source']]},
            'fact': {'field': 'meeting', 'value': 'meeting', 'kind': 'reported_plan', 'outcome': 'planned',
                     'when': {'precision': 'instant', 'at': self.at}},
        }, 'meeting')
        self.state('conditional', 'formal', until_event=trigger['source'])
        self.address(503)
