"""Private event history with verified sources and independent corrections."""
from datetime import datetime, timedelta, timezone
import hashlib

import psycopg

from services.common.register import register
from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture
from services.memory.gateway_transit import UpstreamError
from services.memory.story_worker import run_once


class StoryMemoryTest(MemoryEventFixture):
    def setUp(self):
        super().setUp()
        token = self.token + '-story'
        with psycopg.connect(DSN) as db:
            register(db, {'app_id': self.token, 'config_revision': 2, 'tenants': ['test'],
                          'config': {'memory_mode': 'standard', 'profile_integration': False,
                                     'allowed_memory_policies': ['standard', 'read-previous', 'off'],
                                     'personal_stories_v1': True, 'personal_plan_followup_v1': True},
                          'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                                         'principal': 'backend', 'tenants': ['test'],
                                         'permissions': ['event.write', 'memory.search', 'memory.plan_followup']}})
        self.second = '/sessions/' + self.open('second')['session_id']

    def event(self, name, turn, data, *, modality='text', speaker='user', revision=1, at=None):
        event_id = name if revision == 1 else f'{name}-{revision}'
        body = {'write_ref': self.session['write_ref'], 'policy_epoch': self.session['stamp']['policy_epoch'],
                'branch_rev': self.session['stamp']['branch_rev'],
                'event': {'meta': {'event_id': event_id, 'turn_id': turn, 'source_id': name, 'source_rev': revision,
                                   'speaker': speaker, 'role': 'user' if speaker == 'user' else 'agent',
                                   'origin': 'conversation', 'at': (at or datetime.now(timezone.utc)).isoformat(),
                                   'modality': modality}, 'data': data}}
        return self.post(self.path+'/events', body, event_id, suffix='-story')['source']

    def say(self, name, words):
        return self.event(name, name, {'kind': 'message', 'stage': 'final_input', 'text': words})['id']

    def question(self, op, **extra):
        return self.post(self.path+'/story-question', {'op': op, 'turn_id': 'ask', **extra},
                         op, suffix='-story')

    def process(self, operation, changes, *, title=None, story=None, accepted=None):
        proposal = {'operation': operation, 'title': title, 'story_id': story,
                    'changes': [{'property': prop, 'value': value, 'quote': quote}
                                for prop, value, quote in changes]}
        accepted = {prop for prop, _, _ in changes} if accepted is None else accepted
        with psycopg.connect(DSN, autocommit=True) as db:
            self.assertTrue(run_once(db, lambda *_: proposal, lambda *_: accepted))

    def story(self, reference, status=200, suffix='-story'):
        return self.post(self.second+'/story-read', {'story_id': reference}, 'story-read', status, suffix)

    def test_failed_extraction_retries_once_soon_without_reordering(self):
        source = self.say('first', 'Жду итогов конкурса.')
        self.say('later', 'Итоги объявили.')

        def fail(*_):
            raise UpstreamError()

        with psycopg.connect(DSN, autocommit=True) as db:
            for first in (True, False):
                self.assertTrue(run_once(db, fail))
                status, remaining = db.execute("""SELECT status, lease_until-clock_timestamp()
                    FROM memory_story_inputs WHERE source_id=%s""", (source,)).fetchone()
                self.assertEqual(status, 'pending')
                self.assertGreater(remaining.total_seconds(), 0)
                self.assertEqual(remaining.total_seconds() <= 15, first)
                self.assertFalse(run_once(db, fail))
                db.execute("""UPDATE memory_story_inputs SET lease_until=clock_timestamp()
                    WHERE source_id=%s""", (source,))
        self.process('skip', [])
        self.process('skip', [])

    def test_plans_by_local_day_reopen_latest_schedule_only(self):
        day = dict(zone='Europe/Moscow', start='2026-12-15T21:00:00Z', before='2026-12-16T21:00:00Z')
        def plans(status=200, suffix='-story', **extra):
            return self.post(self.second+'/story-read', {'scheduled': day, **extra}, 'plans', status, suffix)

        exam = self.say('first-plan', 'Через час экзамен.')
        self.assertEqual(plans()['status'], 'partial')
        self.process('create', [('schedule', '2026-12-15T21:01:00Z', 'Через час')], title='экзамен')
        self.assertEqual(plans()['stories'][0]['story_id'], exam)
        plans(403, '-foreign')
        plans(400, topic='экзамен')
        plans(400, scheduled=dict(day, before='2026-12-17T21:00:00Z'))
        self.say('other', 'Сегодня ещё репетиция.')
        self.process('create', [('schedule', '2026-12-16', 'Сегодня')], title='репетиция')
        self.assertEqual(plans()['status'], 'many')
        self.say('move', 'Экзамен перенесли на завтра.')
        self.process('update', [('schedule', '2026-12-16T21:00:00Z', 'завтра')], story=exam)
        self.assertEqual([s['title'] for s in plans()['stories']], ['репетиция'])
        self.revoke(['move'])
        self.assertEqual([s['title'] for s in plans()['stories']], ['репетиция'])
        self.revoke(['other'], 'revoke-other')
        self.assertEqual(plans()['status'], 'none')

    def test_scoped_updates_and_revocation(self):
        story = self.say('first-plan', 'Завтра репетиция на сцене.')
        self.process('create', [('schedule', 'завтра', 'Завтра')], title='репетиция')
        self.assertEqual(self.story(story)['status'], 'one')
        self.story(story, status=403, suffix='-foreign')
        self.say('review', 'Репетиция прошла отлично.')
        self.assertEqual(self.story(story)['status'], 'partial')
        self.process('update', [('impression', 'отлично', 'прошла отлично')], story=story)
        self.say('later', 'На концерт не отобрали.')
        self.process('update', [('result', 'не отобрали', 'не отобрали')], story=story)
        fields = {fact['property']: fact['value'] for fact in self.story(story)['stories'][0]['facts']}
        self.assertEqual(fields, {'schedule': 'завтра', 'impression': 'отлично', 'result': 'не отобрали'})
        self.revoke(['later'])
        fields = {fact['property']: fact['value'] for fact in self.story(story)['stories'][0]['facts']}
        self.assertEqual(fields, {'schedule': 'завтра', 'impression': 'отлично'})

    def test_rejects_proposal_without_exact_evidence(self):
        story = self.say('question', 'Меня приняли?')
        self.process('create', [('result', 'приняли', 'Меня приняли.')], title='приняли')
        self.assertEqual(self.story(story)['status'], 'none')

    def test_partial_verification_keeps_only_supported_changes(self):
        source = self.say('first', 'Репетиция прошла хорошо. Не знаю, взяли ли меня в состав.')
        self.process('create', [('impression', 'прошла хорошо', 'прошла хорошо'),
                                ('result', 'взяли', 'взяли ли меня')], title='Репетиция',
                     accepted={'impression'})
        facts = {fact['property'] for fact in self.story(source)['stories'][0]['facts']}
        self.assertEqual(facts, {'impression'})

    def test_event_titles_survive_russian_case_changes_and_an_invitation_is_not_a_fact(self):
        study = self.say('first', 'Я сдал экзамен по истории.')
        self.process('create', [('participation', 'сдал экзамен', 'Я сдал экзамен')], title='экзамен по истории')
        invitation = self.say('invitation', 'Давай поговорим об экзамене.')
        self.process('create', [('initiative', 'allow', 'Давай поговорим об экзамене')], title='экзамене')
        self.assertEqual(self.story(invitation)['status'], 'none')
        result = self.post(self.second+'/story-read', {'topic': 'экзамене'}, 'inflected', suffix='-story')
        self.assertEqual(result['status'], 'one')
        self.assertEqual(result['stories'][0]['story_id'], study)

    def test_corrected_anchor_cannot_inherit_the_previous_event_result(self):
        story = self.say('first', 'Был на выставке. Выставка прошла хорошо.')
        self.process('create', [('impression', 'прошла хорошо', 'Выставка прошла хорошо')], title='выставке')
        corrected = self.event('first', 'first', {'kind': 'message', 'stage': 'final_input',
                                                  'text': 'Был на экскурсии.'}, revision=2)
        self.assertEqual(corrected['id'], story)
        self.assertEqual(self.story(story)['status'], 'partial')
        self.process('create', [('participation', 'был', 'Был на экскурсии')], title='экскурсии')
        current = self.story(story)['stories'][0]
        self.assertEqual(current['title'], 'экскурсии')
        self.assertEqual([fact['property'] for fact in current['facts']], ['participation'])

    def test_expired_reply_cannot_reopen_the_question(self):
        story = self.say('first', 'После ярмарки жду ответа. Можешь спросить.')
        self.process('create', [('expected_result', 'ответ', 'жду ответа'),
                                ('initiative', 'allow', 'Можешь спросить')], title='ярмарки')
        claimed = self.question('claim', topic='ярмарке')
        self.assertEqual(claimed['status'], 'held')
        attempt = {'attempt_id': claimed['attempt_id']}
        self.assertEqual(self.question('issue', **attempt)['status'], 'issued')
        at = datetime.now(timezone.utc) - timedelta(seconds=181)
        text = claimed['question']
        q = self.event('output', 'ask', {'kind': 'message', 'stage': 'generated', 'text': text},
                       speaker='app', at=at)
        delivery = self.event('shown', 'ask', {'kind': 'delivery', 'confirmed': 'shown', 'target': q,
                              'prefix_chars': len(text)}, speaker='app', at=at)
        self.assertEqual(self.question('confirm', **attempt, question=q, start=0, end=len(text),
                                       delivery=delivery)['status'], 'delivered')
        reply = self.event('late', 'next', {'kind': 'message', 'stage': 'final_input', 'text': 'Да.'})
        self.assertEqual(self.post(self.path+'/story-reply', {**attempt, 'reply': reply},
                                   'late-reply', suffix='-story')['status'], 'none')
        self.process('skip', [])
        facts = {fact['property'] for fact in self.story(story)['stories'][0]['facts']}
        self.assertNotIn('result_received', facts)

    def test_pronoun_gets_only_the_linked_anchor_and_requires_its_question(self):
        self.say('other', 'Вчера я ходил в музей.')
        self.process('create', [('participation', 'ходил в музей', 'ходил в музей')], title='музей')
        anchor = 'Я отдал старую карту на реставрацию. Жду ответа. Можешь спросить.'
        story = self.say('first', anchor)
        self.process('create', [('expected_result', 'ответ', 'Жду ответа'),
                                ('initiative', 'allow', 'Можешь спросить')], title='реставрацию')
        claim = self.question('claim', topic='реставрацию')
        attempt = {'attempt_id': claim['attempt_id']}
        self.assertEqual(self.question('issue', **attempt)['status'], 'issued')
        text = claim['question']
        output = self.event('output', 'ask', {'kind': 'message', 'stage': 'generated', 'text': text}, speaker='app')
        shown = self.event('shown', 'ask', {'kind': 'delivery', 'confirmed': 'shown', 'target': output,
                                           'prefix_chars': len(text)}, speaker='app')
        self.assertEqual(self.question('confirm', **attempt, question=output, start=0, end=len(text),
                                       delivery=shown)['status'], 'delivered')
        answer = 'Да, её удалось спасти.'
        reply = self.event('reply', 'next', {'kind': 'message', 'stage': 'final_input', 'text': answer})
        self.assertEqual(self.post(self.path+'/story-reply', {**attempt, 'reply': reply},
                                   'link', suffix='-story')['status'], 'accepted')

        def propose(_, snapshot):
            self.assertEqual([x['event_context'] for x in snapshot['candidates'] if 'event_context' in x], [anchor])
            self.assertEqual(snapshot['question']['story_id'], story)
            return {'operation': 'update', 'story_id': story, 'title': None,
                    'changes': [{'property': 'result', 'value': 'удалось спасти', 'quote': answer}]}

        with psycopg.connect(DSN, autocommit=True) as db:
            self.assertTrue(run_once(db, propose, lambda *_: {'result'}))
        facts = lambda: {x['property']: x['quote'] for x in self.story(story)['stories'][0]['facts']}
        self.assertEqual(facts()['result'], answer)
        self.revoke(['shown'])
        self.assertNotIn('result', facts())

    def test_short_reply_follows_the_delivered_question_inside_an_answer(self):
        story = self.say('first', 'После репетиции жду ответа. Можешь спросить.')
        self.process('create', [('expected_result', 'ответ', 'жду ответа'),
                                ('initiative', 'allow', 'Можешь спросить')], title='репетиции')
        claimed = self.question('claim', topic='репетиция')
        self.assertEqual(claimed['status'], 'held')
        attempt = {'attempt_id': claimed['attempt_id']}
        self.assertEqual(self.question('issue', **attempt)['status'], 'issued')
        self.assertEqual(self.question('issue', **attempt)['status'], 'none')
        self.event('invitation', 'ask', {'kind': 'message', 'stage': 'final_input',
                                        'text': 'Давай поговорим о репетиции.'})
        # A background job for the invitation itself could incorrectly advance
        # the story revision and prevent the genuine short reply from binding.
        self.assertEqual(self.story(story)['status'], 'one')
        intro, question = '🎵 Хорошо. ', claimed['question']
        q = self.event('output', 'ask', {'kind': 'message', 'stage': 'generated',
                       'text': intro + question + ' Расскажи, если хочется.'}, modality='voice', speaker='app')
        shown = self.event('shown', 'ask', {'kind': 'delivery', 'confirmed': 'shown', 'target': q,
                           'prefix_chars': len(intro + question)}, modality='voice', speaker='app')
        cut = self.event('cut', 'ask', {'kind': 'delivery', 'confirmed': 'played', 'target': q,
                          'prefix_chars': len(intro + question) - 1}, modality='voice', speaker='app')
        span = {'question': q, 'start': len(intro), 'end': len(intro + question)}
        self.assertEqual(self.question('confirm', **attempt, **span, delivery=shown)['status'], 'none')
        self.assertEqual(self.question('confirm', **attempt, **span, delivery=cut)['status'], 'none')
        played = self.event('played', 'ask', {'kind': 'delivery', 'confirmed': 'played', 'target': q,
                             'prefix_chars': len(intro + question)}, modality='voice', speaker='app')
        self.assertEqual(self.question('confirm', **attempt, **span, delivery=played)['status'], 'delivered')
        reply = self.event('reply', 'next', {'kind': 'message', 'stage': 'final_input', 'text': 'Да.'})
        for _ in range(2):
            self.assertEqual(self.post(self.path+'/story-reply', {**attempt, 'reply': reply},
                                      'link', suffix='-story')['status'], 'accepted')
        self.process('update', [('result_received', 'да', 'Да')], story=story)
        self.assertEqual(self.post(self.path+'/story-reply', {**attempt, 'reply': reply},
                                  'retry-after-publication', suffix='-story')['status'], 'accepted')
        facts = {fact['property'] for fact in self.story(story)['stories'][0]['facts']}
        self.assertIn('result_received', facts)
        self.assertNotIn('result', facts)
        self.revoke(['output'])
        facts = {fact['property'] for fact in self.story(story)['stories'][0]['facts']}
        self.assertNotIn('result_received', facts)

    def test_future_day_is_relative_to_the_local_report_date(self):
        from services.memory.described_time import matches_description
        at = datetime(2026, 1, 1, 22, tzinfo=timezone.utc)
        filters = {'described': {'zone': 'Europe/Moscow', 'start': datetime(2026, 1, 2, 21, tzinfo=timezone.utc),
                                 'before': datetime(2026, 1, 3, 21, tzinfo=timezone.utc)}}
        self.assertTrue(matches_description('Завтра репетиция.', at, filters))
        self.assertFalse(matches_description('Послезавтра репетиция.', at, filters))

    def test_description_filters_before_the_first_page_and_distinguishes_report_time(self):
        at = datetime(2026, 1, 2, 10, tzinfo=timezone.utc)

        def say(key, text):
            source = self.event(key, key, {'kind': 'message', 'stage': 'final_input', 'text': text}, at=at)
            self.process('skip', [])
            return source

        for n in range(6):
            say('venue'+str(n), '31 декабря я ходил в театр.')
            say('other'+str(n), 'Вчера я ходил к мастеру.')
        say('undated', 'Я ходил к врачу.')
        say('ambiguous', '31 декабря я ходил к врачу и вчера тоже.')
        chosen = say('chosen', '31 декабря я ходил к настройщику пианино.')
        period = {'zone': 'Europe/Moscow', 'start': '2025-12-31T00:00:00+03:00',
                  'before': '2026-01-01T00:00:00+03:00'}
        filters = {'area': 'relation', 'same_contact': True, 'visit': 'person', 'described': period}
        body = {'lookup': {'query': 'ходил'}, 'purpose': 'direct_answer', 'view': {'mode': 'live'},
                'filters': filters, 'limit': 1}
        result = self.post(self.second+'/recall', body, 'dated')
        self.assertTrue(result['coverage']['description'])
        self.assertEqual([x['evidence']['ref'] for x in result['hits']], [chosen])
        filters['event_before'] = period['before']
        self.assertEqual(self.post(self.second+'/recall', body, 'reported')['hits'], [])
        del filters['same_contact']
        self.post(self.second+'/recall', body, 'outside', status=400)
        filters['same_contact'] = True
        period['zone'] = 'Unknown/Nowhere'
        self.post(self.second+'/recall', body, 'bad-zone', status=400)
