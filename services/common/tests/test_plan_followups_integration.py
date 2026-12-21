"""Memory permits at most one delivered question about an unresolved plan."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib

from services.common.register import register
from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture


class PlanFollowupTest(MemoryEventFixture):
    def setUp(self):
        super().setUp()
        import psycopg
        with psycopg.connect(DSN) as db:
            register(db, {'app_id': self.token, 'config_revision': 2, 'tenants': ['test'],
                          'config': {'memory_mode': 'standard', 'profile_integration': False,
                                     'allowed_memory_policies': ['standard', 'read-previous', 'off'],
                                     'personal_plan_followup_v1': True},
                          'credential': {'sha256': hashlib.sha256((self.token+'-initiative').encode()).hexdigest(),
                                         'principal': 'backend', 'tenants': ['test'],
                                         'permissions': ['memory.plan_followup', 'memory.search', 'event.write']}})
        self.second = '/sessions/' + self.open('second')['session_id']

    def remember_plan(self, days=-3, source='interview', text=None):
        now = datetime.now(timezone.utc)
        self.at = (now - timedelta(days=4)).isoformat()
        basis = (self.call_event(source, 'historical', {'kind': 'message', 'stage': 'final_input', 'text': text})
                 if text else self.append(source)['source'])
        self.at = now.isoformat()
        saved = self.post(self.path+'/commands', {'op': 'remember', 'area': 'relation',
            'write_ref': self.session['write_ref'], 'basis': {'refs': [basis]},
            'fact': {'field': 'plan.interview', 'value': 'собеседование', 'kind': 'reported_plan',
                     'when': {'precision': 'day', 'date': (now+timedelta(days=days)).date().isoformat(),
                              'zone': 'UTC'}, 'outcome': 'planned'}}, 'plan-'+source)
        return basis['id'], saved

    def follow(self, path, operation='claim', attempt=None, status=200, suffix='-initiative', **extra):
        body = {'op': operation, 'turn_id': 'turn.1'}
        if attempt:
            body['attempt_id'] = attempt
        return self.post(path+'/plan-followup', {**body, **extra}, operation, status, suffix)

    def call_event(self, name, turn, data, *, modality='voice', speaker='user', at=None):
        body = {'write_ref': self.session['write_ref'], 'policy_epoch': self.session['stamp']['policy_epoch'],
                'branch_rev': self.session['stamp']['branch_rev'],
                'event': {'meta': {'event_id': name, 'turn_id': turn, 'source_id': name, 'source_rev': 1,
                                   'speaker': speaker, 'role': 'user' if speaker == 'user' else 'agent',
                                   'origin': 'conversation', 'at': at or self.at, 'modality': modality},
                          'data': data}}
        return self.post(self.path+'/events', body, name)['source']

    def question(self):
        attempt = self.follow(self.path)['attempt_id']
        self.assertEqual(self.follow(self.path, 'issue', attempt)['status'], 'issued')
        self.call_event('invitation', 'turn.1', {'kind': 'message', 'stage': 'final_input',
                                                'text': 'Давай поговорим о собеседовании.'})
        question = 'Есть новости о собеседовании?'
        generated = self.call_event('generated', 'turn.1',
                                    {'kind': 'message', 'stage': 'generated', 'text': question}, speaker='app')
        self.call_event('displayed', 'turn.1', {'kind': 'delivery', 'target': generated,
                                              'confirmed': 'shown', 'prefix_chars': len(question)}, speaker='app')
        return attempt, generated, len(question)

    def test_import_preserves_legacy_evidence_and_respects_revocation(self):
        import psycopg

        story, legacy_plan = self.remember_plan(
            text='У меня будет собеседование. Жду решения после него. Можешь спросить позже.')
        attempt, generated, size = self.question()
        self.call_event('heard', 'turn.1', {'kind': 'delivery', 'target': generated,
                                           'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        self.assertEqual(self.follow(self.path, 'confirm', attempt), {'status': 'delivered'})
        reply = self.call_event('good', 'turn.2', {'kind': 'message', 'stage': 'final_input',
                                                 'text': 'Да, прошло хорошо.'})
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=reply), {'status': 'recorded'})
        with psycopg.connect(DSN) as db:
            self.assertGreaterEqual(db.execute('SELECT memory_link_legacy_stories()').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT memory_link_legacy_stories()').fetchone(), (0,))
            register(db, {'app_id': self.token, 'config_revision': 3, 'tenants': ['test'],
                          'config': {'memory_mode': 'standard', 'profile_integration': False,
                                     'allowed_memory_policies': ['standard', 'read-previous', 'off'],
                                     'personal_plan_followup_v1': True, 'personal_stories_v1': True},
                          'credential': {'sha256': hashlib.sha256((self.token+'-initiative').encode()).hexdigest(),
                                         'principal': 'backend', 'tenants': ['test'],
                                         'permissions': ['memory.plan_followup', 'memory.search', 'event.write']}})
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'outcome', 'outcome': 'good'})
        route = self.second+'/story-read'
        self.post(route, {'story_id': story}, 'foreign', 403, '-foreign')
        [found] = self.post(route, {'story_id': story}, 'imported', suffix='-initiative')['stories']
        self.assertEqual(found['title'], 'собеседование')
        self.assertEqual([fact['property'] for fact in found['facts']], ['impression', 'schedule'])
        self.assertEqual(found['facts'][0]['basis'], {'id': reply['id'], 'rev': reply['rev']})
        self.assertEqual(found['facts'][0]['value'], 'прошло хорошо')
        self.assertEqual(found['facts'][1]['basis'], {'id': story, 'rev': 1})
        self.revoke(['heard'])
        [reopened] = self.post(route, {'story_id': story}, 'discarded', suffix='-initiative')['stories']
        self.assertEqual([fact['property'] for fact in reopened['facts']], ['schedule'])
        # A reprocessed explicit permission and expectation cannot reopen an issued old question.
        with psycopg.connect(DSN) as db:
            for prop, value, quote in [('expected_result', 'решение', 'Жду решения после него'),
                                       ('initiative', 'allow', 'Можешь спросить позже')]:
                db.execute('''INSERT INTO memory_story_changes
                    (story_id,source_id,source_rev,property,value,quote,revision)
                    VALUES (%s,%s,1,%s,%s,%s,1)''', (story, story, prop, value, quote))
        claimed = self.post(self.second+'/story-question', {'op': 'claim', 'turn_id': 'repeat',
                            'topic': 'собеседование'}, 'repeat', suffix='-initiative')
        self.assertEqual(claimed, {'status': 'none'})
        unproven, _ = self.remember_plan(source='missing-evidence')
        with psycopg.connect(DSN) as db:
            db.execute('SELECT memory_link_legacy_stories()')
            self.assertIsNone(db.execute('SELECT 1 FROM memory_story_legacy_links WHERE story_id=%s',
                                         (unproven,)).fetchone())
        moved = self.call_event('moved', 'revision', {'kind': 'message', 'stage': 'final_input',
                                                      'text': 'У меня будет другое собеседование.'})
        with psycopg.connect(DSN) as db:
            version = db.execute('SELECT version FROM memory_subject_versions WHERE app_id=%s AND user_id=%s',
                                 (self.token, 'user')).fetchone()[0]
        self.post(self.path+'/commands', {'op': 'revise', 'area': 'relation',
                  'write_ref': self.session['write_ref'], 'basis': {'refs': [moved]},
                  'record_id': legacy_plan['record_id'], 'if_version': version,
                  'fact': {'field': 'plan.interview', 'value': 'собеседование', 'kind': 'reported_plan',
                           'outcome': 'moved'}}, 'moved-plan')
        with psycopg.connect(DSN) as db:
            db.execute('UPDATE memory_story_inputs SET status=%s WHERE app_id=%s', ('processed', self.token))
            self.assertEqual(db.execute('SELECT memory_link_legacy_stories()').fetchone(), (1,))
            self.assertEqual(db.execute('SELECT memory_link_legacy_stories()').fetchone(), (0,))
        [new_story] = self.post(route, {'story_id': moved['id']}, 'moved-story', suffix='-initiative')['stories']
        self.assertEqual([(fact['property'], fact['value']) for fact in new_story['facts']], [('schedule', 'moved')])

    def test_exact_short_reply_requires_full_playback_and_survives_reopen(self):
        self.remember_plan()
        attempt, generated, size = self.question()
        self.call_event('heard', 'turn.1', {'kind': 'delivery', 'target': generated,
                                          'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        reply = self.call_event('good', 'turn.2', {'kind': 'message', 'stage': 'final_input',
                                                 'text': 'Да, прошло хорошо.'})
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=reply), {'status': 'none'})
        self.assertEqual(self.follow(self.path, 'confirm', attempt), {'status': 'delivered'})
        self.assertEqual(self.follow(self.second, 'reply', attempt, reply=reply), {'status': 'none'})
        for _ in range(2):
            self.assertEqual(self.follow(self.path, 'reply', attempt, reply=reply), {'status': 'recorded'})
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'outcome', 'outcome': 'good'})
        self.remember_plan(days=-1, source='other')
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'ambiguous'})
        split = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)-timedelta(days=2)
        self.assertEqual(self.follow(self.second, 'outcome', event_before=split.isoformat()),
                         {'status': 'outcome', 'outcome': 'good'})
        distant = (datetime.now(timezone.utc)-timedelta(days=20)).isoformat()
        self.assertEqual(self.follow(self.second, 'outcome', event_before=distant), {'status': 'none'})
        self.revoke(['good'])
        self.assertEqual(self.follow(self.second, 'outcome', event_before=split.isoformat()), {'status': 'none'})

    def test_partial_playback_cannot_attach_reply(self):
        self.remember_plan()
        attempt, generated, size = self.question()
        self.call_event('partial', 'turn.1', {'kind': 'delivery', 'target': generated,
                                             'confirmed': 'played', 'prefix_chars': size-1}, speaker='app')
        self.follow(self.path, 'confirm', attempt)
        reply = self.call_event('good', 'turn.2', {'kind': 'message', 'stage': 'final_input',
                                                 'text': 'Да, прошло хорошо.'})
        self.call_event('late-playback', 'turn.1', {'kind': 'delivery', 'target': generated,
                                                  'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=reply), {'status': 'none'})

    def test_direct_outcome_uses_search_permission_and_current_sources(self):
        self.remember_plan()
        attempt, generated, size = self.question()
        self.call_event('heard', 'turn.1', {'kind': 'delivery', 'target': generated,
                                          'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        self.follow(self.path, 'confirm', attempt)
        reply = self.call_event('good', 'turn.2', {'kind': 'message', 'stage': 'final_input',
                                                 'text': 'Да, прошло хорошо.'})
        self.follow(self.path, 'reply', attempt, reply=reply)
        route = self.second+'/plan-outcome'
        self.follow(self.second, 'outcome', status=403, suffix='')
        known = self.post(route, {}, 'history')
        self.assertEqual((known['status'], known['outcome']), ('outcome', 'good'))
        self.post(route, {'min_version': known['stamp']['version']+1}, 'old-version', 409)
        self.post(route, {}, 'foreign-history', 403, '-foreign')
        self.post(route, {'op': 'claim'}, 'invalid-history', 400)
        self.revoke(['generated'])
        self.assertEqual(self.post(route, {}, 'after-question-revoke')['status'], 'unknown')

    def test_followup_cannot_skip_intervening_or_ambiguous_reply(self):
        self.remember_plan()
        attempt, generated, size = self.question()
        self.call_event('heard', 'turn.1', {'kind': 'delivery', 'target': generated,
                                          'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        self.follow(self.path, 'confirm', attempt)
        first = self.call_event('uncertain', 'turn.2', {'kind': 'message', 'stage': 'final_input', 'text': 'Да.'})
        next_reply = self.call_event('late', 'turn.3', {'kind': 'message', 'stage': 'final_input',
                                                      'text': 'Да, прошло хорошо.'})
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=first), {'status': 'none'})
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=next_reply), {'status': 'none'})
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'none'})

    def test_waiting_for_a_decision_then_newer_statement(self):
        self.remember_plan()
        attempt, generated, size = self.question()
        self.call_event('heard', 'turn.1', {'kind': 'delivery', 'target': generated,
                                          'confirmed': 'played', 'prefix_chars': size}, speaker='app')
        self.follow(self.path, 'confirm', attempt)
        reply = self.call_event('waiting', 'turn.2', {'kind': 'message', 'stage': 'final_input',
                                                    'text': 'Сходил, жду решения.'})
        self.assertEqual(self.follow(self.path, 'reply', attempt, reply=reply), {'status': 'recorded'})
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'outcome', 'outcome': 'waiting'})
        later = (datetime.fromisoformat(self.at)+timedelta(milliseconds=1)).isoformat()
        self.call_event('new-decision', 'turn.3', {'kind': 'message', 'stage': 'final_input',
                                                  'text': 'По этому собеседованию мне уже ответили.'}, at=later)
        self.assertEqual(self.follow(self.second, 'outcome'), {'status': 'none'})

    def test_one_question_across_two_calls_and_confirmed_delivery(self):
        self.remember_plan()
        self.follow(self.path, status=403, suffix='')
        calls = (self.path, self.second)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.follow, calls))
        self.assertCountEqual([item['status'] for item in results], ['held', 'none'])
        first, second = sorted(calls, key=lambda path: results[calls.index(path)]['status'])
        attempt = self.follow(first)['attempt_id']
        self.assertEqual(self.follow(second, 'issue', attempt)['status'], 'none')
        self.assertEqual(self.follow(first, 'release', attempt)['status'], 'released')
        next_attempt = self.follow(second)['attempt_id']
        self.assertEqual(self.follow(second, 'confirm', next_attempt)['status'], 'none')
        self.assertEqual(self.follow(second, 'issue', next_attempt)['status'], 'issued')
        self.assertEqual(self.follow(second, 'issue', next_attempt)['status'], 'none')
        self.assertEqual(self.follow(second, 'release', next_attempt)['status'], 'none')
        self.assertEqual(self.follow(first)['status'], 'none')
        self.assertEqual(self.follow(second, 'confirm', next_attempt)['status'], 'delivered')
        self.assertEqual(self.follow(second, 'confirm', next_attempt)['status'], 'delivered')
        self.assertEqual(self.follow(first)['status'], 'none')

    def test_future_plan_is_not_eligible(self):
        self.remember_plan(days=3)
        self.assertEqual(self.follow(self.path)['status'], 'none')

    def test_second_interview_invalidates_held_question(self):
        _, first = self.remember_plan(source='first')
        attempt = self.follow(self.path)['attempt_id']
        _, second = self.remember_plan(source='second')
        self.assertNotEqual(first['record_id'], second['record_id'])
        self.assertEqual(self.follow(self.path, 'issue', attempt)['status'], 'none')
        self.assertEqual(self.follow(self.second)['status'], 'none')

    def test_denial_after_claim_closes_initiative(self):
        _, plan = self.remember_plan()
        attempt = self.follow(self.path)['attempt_id']
        self.post(self.path+'/commands', {'op': 'set_mention', 'area': 'relation',
            'record_id': plan['record_id'], 'if_version': plan['stamp']['version'],
            'initiative': 'deny'}, 'deny')
        self.assertEqual(self.follow(self.path, 'issue', attempt)['status'], 'none')
        self.assertEqual(self.follow(self.second)['status'], 'none')

    def test_outcome_or_revocation_between_claim_and_issue(self):
        source_id, _ = self.remember_plan()
        attempt = self.follow(self.path)['attempt_id']
        # A newer owner's statement must suppress the question immediately,
        # regardless of whether a worker has extracted its outcome yet.
        payload = {'write_ref': self.session['write_ref'], 'policy_epoch': self.session['stamp']['policy_epoch'],
                   'branch_rev': self.session['stamp']['branch_rev'],
                   'event': {'meta': {'event_id': 'outcome', 'turn_id': 'next', 'source_id': 'outcome',
                                      'source_rev': 1, 'speaker': 'user', 'role': 'user',
                                      'origin': 'conversation', 'at': self.at, 'modality': 'text'},
                             'data': {'kind': 'message', 'stage': 'final_input',
                                      'text': 'Интервью отменилось.'}}}
        self.post(self.path+'/events', payload, 'outcome')
        self.assertEqual(self.follow(self.path, 'issue', attempt)['status'], 'none')
        self.assertEqual(self.follow(self.second)['status'], 'none')
        self.revoke([source_id])
        self.assertEqual(self.follow(self.second)['status'], 'none')
