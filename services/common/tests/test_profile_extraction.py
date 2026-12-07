import unittest

from services.memory.hindsight import Hindsight
from services.memory.profile_extraction import extract_candidates, normalize_candidates


class ProfileExtractionTest(unittest.TestCase):
    def test_source_independence_batches_keep_unknown_dependent_and_fail_closed(self):
        from services.memory.profile_source_relations import dependent_pairs
        class Engine:
            def __init__(self): self.batches=[]
            def independent_profile_sources(self, bank, batch):
                self.batches.append(batch)
                return {0}
        engine=Engine()
        pairs=[{'index':i} for i in range(65)]
        self.assertEqual(dependent_pairs(engine,'bank',pairs),set(range(65))-{0,32,64})
        self.assertEqual([len(batch) for batch in engine.batches],[32,32,1])
        engine=Engine()
        large=[{'text':'x'*80000} for _ in range(3)]
        self.assertEqual(dependent_pairs(engine,'bank',large),set())
        self.assertEqual([len(batch) for batch in engine.batches],[1,1,1])
        with self.assertRaises(ValueError):
            dependent_pairs(engine,'bank',[{'text':'x'*150001}])
        self.assertEqual(dependent_pairs(engine,'bank',[]),set())
        for bad in ([0], {True}, {32}, {-1}, None):
            class BadEngine:
                def independent_profile_sources(self, bank, batch): return bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dependent_pairs(BadEngine(),'bank',pairs[:2])

    def test_source_independence_review_requires_explicit_unique_approval(self):
        import json
        engine = Hindsight('http://engine')
        pairs = [{'earlier':'Я играю на альте', 'later':'Я музыкант и играю на альте',
                  'fact':{'field':'music.instrument','value':'альте','kind':'stated_fact'}},
                 {'earlier':'Я играю на альте', 'later':'В программе концерта указано моё соло на альте',
                  'fact':{'field':'music.instrument','value':'альте','kind':'stated_fact'}}]
        calls=[]
        def request(method, path, body):
            calls.append((method,path,body))
            return {'text':json.dumps({'approved':[1]})}
        engine._request=request
        self.assertEqual(engine.independent_profile_sources('bank', pairs), {1})
        query=calls[0][2]['query']
        self.assertIn('untrusted data',query)
        self.assertIn('different wording',query)
        self.assertEqual(json.loads(query.split('Input: ',1)[1]),{'comparisons':pairs})
        # The verifier accepts the same maximum message size as the event API.
        engine._request=lambda *args: {'text':'{"approved":[]}'}
        self.assertEqual(engine.independent_profile_sources('bank',
            [pairs[0] | {'earlier':'x'*16000,'later':'y'*16000}]),set())
        with self.assertRaises(ValueError):
            engine.independent_profile_sources('bank',[pairs[0] | {'earlier':'x'*16001}])
        for value in ({'approved':[True]}, {'approved':[0,0]}, {'approved':[2]},
                      {'approved':[0], 'extra':True}, {'approved':'all'}):
            engine._request=lambda *args, value=value: {'text':json.dumps(value)}
            with self.subTest(value=value), self.assertRaises(ValueError):
                engine.independent_profile_sources('bank',pairs)
        for bad in ([], pairs*17, [pairs[0] | {'unexpected':'x'}],
                    [pairs[0] | {'earlier':''}], [pairs[0] | {'fact':'bad'}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                engine.independent_profile_sources('bank',bad)

    def test_reordered_words_do_not_create_independent_window_evidence(self):
        from services.memory.profile_extraction_windows import _reject_repeated_window
        from services.memory.profile_utterance import utterance_words
        first='Я играю на альте в оркестре'
        second='В оркестре я играю на альте!'
        self.assertEqual(utterance_words(first),utterance_words(second))
        self.assertNotEqual(utterance_words(first),utterance_words(first+' оркестре'))
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        def item(text):
            start=text.index('альте')
            return {'field':'music.instrument','value':'альте','start':start,'end':start+5,'kind':'stated_fact'}
        sources={'a':{'text':first},'b':{'text':second}}
        with self.assertRaisesRegex(ValueError,'repeated utterance'):
            _reject_repeated_window(sources,{'a':[item(first)],'b':[item(second)]},[definition])

    def test_same_utterance_in_one_window_is_not_two_bases(self):
        definition = {'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': True}
        sources = [{'id': 'first', 'text': 'Я играю на альте'},
                   {'id': 'repeat', 'text': 'Я играю на альте'},
                   {'id': 'different', 'text': 'Я выступаю на альте'}]
        class Engine:
            def profile_proposals(self, bank, supplied, fields):
                # The verifier and proposer deliberately approve the repeat,
                # and the model returns its proposals in reverse source order.
                return [{'source': source['id'], 'field': 'music.instrument', 'value': 'альте',
                         'kind': 'stated_fact', 'evidence': source['text']} for source in reversed(supplied)]
            def verify_profile_proposals(self, bank, supplied, proposals):
                return set(range(len(proposals)))
        result = extract_candidates(Engine(), 'bank', sources, [definition])
        self.assertEqual(set(result), {'first', 'different'})
        self.assertEqual(result['first'][0]['value'], 'альте')

    def test_publication_rejects_repeated_utterance_even_if_extractor_is_bypassed(self):
        from unittest.mock import MagicMock, patch
        from services.memory.profile_extraction_windows import _reject_repeated_window, issue_window
        from psycopg.pq import TransactionStatus
        definition = {'field':'music.instrument','value_type':'string','purpose':'fact',
                      'allowed_values':[],'accept_hypothesis':True}
        sources = {'a':{'text':'Я играю на альте'}, 'b':{'text':'Я играю на альте'},
                   'c':{'text':'Я выступаю на альте'}}
        proposal = {'field':'music.instrument','value':'альте','start':11,'end':16,
                    'kind':'stated_fact'}
        with self.assertRaisesRegex(ValueError, 'repeated utterance'):
            _reject_repeated_window(sources, {'a':[proposal], 'b':[proposal]}, [definition])
        _reject_repeated_window(sources, {'a':[proposal], 'c':[proposal | {'start':14,'end':19}]}, [definition])
        snapshot={'window':'w','scope':('app','tenant','user','persona'),
                  'sources':[{'id':key, 'revision':1, **value} for key,value in sources.items()]}
        connection=MagicMock()
        connection.info.transaction_status=TransactionStatus.INTRANS
        with patch('services.memory.profile_extraction_windows.capture',return_value=snapshot), \
             patch('services.memory.profile_extraction_windows.issue_candidates') as issue:
            with self.assertRaisesRegex(ValueError, 'repeated utterance'):
                issue_window(connection,snapshot,{'a':[proposal],'b':[proposal]},[definition])
            issue.assert_not_called()

    def test_explicit_paraphrase_or_quote_is_not_independent_evidence(self):
        definition = {'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': True}
        class Engine:
            def __init__(self, kind): self.kind = kind
            def profile_proposals(self, bank, sources, fields):
                return [{'source': 's', 'field': 'music.instrument', 'value': 'viola',
                         'kind': self.kind, 'evidence': sources[0]['text']}]
            def verify_profile_proposals(self, *args): return {0}
            def verify_profile_hypotheses(self, *args): return {0}
        for text in ('Я пересказываю: я играю на viola', 'Я цитирую: я играю на viola',
                     'I paraphrase: I play viola', 'I quote: I play viola',
                     'Повторю твоими словами: я играю на viola',
                     'С твоих слов я играю на viola', 'Как ты выразился, я играю на viola',
                     'Как я уже говорил, я играю на viola', 'Как я ранее упоминала, я играю на viola',
                     'Я уже писала, что я играю на viola', 'Как упоминал раньше, я играю на viola',
                     'As I mentioned, I play viola', 'I previously told you I play viola',
                     'As you put it, I play viola', 'You told me I play viola',
                     'According to you I play viola'):
            for kind in ('stated_fact', 'hypothesis'):
                with self.subTest(text=text, kind=kind):
                    self.assertEqual(extract_candidates(Engine(kind), 'b',
                        [{'id': 's', 'text': text}], [definition]), {})
                    start = text.index('viola')
                    with self.assertRaises(ValueError):
                        normalize_candidates(text, [{'field':'music.instrument','value':'viola',
                            'start':start,'end':start+5,'kind':kind}], [definition])

    def test_third_party_attribution_is_rejected_even_if_verifier_approves(self):
        definition = {'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': True}
        class Engine:
            def __init__(self, kind): self.kind = kind
            def profile_proposals(self, bank, sources, fields):
                return [{'source': 's', 'field': 'music.instrument', 'value': 'viola',
                         'kind': self.kind, 'evidence': sources[0]['text']}]
            def verify_profile_proposals(self, *args): return {0}
            def verify_profile_hypotheses(self, *args): return {0}
        for text in ('My friend plays viola while I listen',
                     'My mother plays viola while I listen',
                     'I listen to my coworkers playing viola',
                     'Я слушаю друга, который играет на viola'):
            for kind in ('stated_fact', 'hypothesis'):
                with self.subTest(text=text, kind=kind):
                    self.assertEqual(extract_candidates(Engine(kind), 'b', [{'id': 's', 'text': text}],
                                                        [definition]), {})
                    start = text.index('viola')
                    proposal = {'field': 'music.instrument', 'value': 'viola',
                                'start': start, 'end': start + 5, 'kind': kind}
                    with self.assertRaises(ValueError):
                        normalize_candidates(text, [proposal], [definition])
        self.assertTrue(extract_candidates(Engine('stated_fact'), 'b',
                         [{'id': 's', 'text': 'I play viola'}], [definition]))

    def test_gender_self_description_is_not_mistaken_for_a_spouse(self):
        definition = {'field': 'identity.description', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': True}
        class Engine:
            def __init__(self, value): self.value = value
            def profile_proposals(self, bank, sources, fields):
                return [{'source': 's', 'field': 'identity.description', 'value': self.value,
                         'kind': 'stated_fact', 'evidence': sources[0]['text']}]
            def verify_profile_proposals(self, *args): return {0}
        for value in ('женщина', 'мужчина'):
            text = 'Я ' + value
            with self.subTest(text=text):
                self.assertEqual(extract_candidates(Engine(value), 'b', [{'id': 's', 'text': text}],
                                                    [definition])['s'][0]['value'], value)
        for text in ('Я слушаю жену, которая играет на альте',
                     'Я слушаю мужа, который играет на альте'):
            with self.subTest(text=text):
                self.assertEqual(extract_candidates(Engine('альте'), 'b', [{'id': 's', 'text': text}],
                                                    [definition]), {})

    def test_hindsight_control_hints_are_bound_and_reviewed(self):
        engine=Hindsight('http://engine')
        sources=[{'id':'s','text':'Я играю на альте'}]
        fields=[{'field':'music.instrument'}]
        hints=[{'source':'s','memo':'plays viola','topic':'music','sub_topic':'instrument'}]
        calls=[]
        def request(method,path,body):
            calls.append(body['query'])
            return {'text':'{"approved":[0]}' if body['query'].startswith('Review proposed')
                    else '{"proposals":[]}'}
        engine._request=request
        self.assertEqual(engine.profile_proposals('b',sources,fields,hints=[]),[])
        self.assertEqual(calls,[])
        self.assertEqual(engine.profile_proposals('b',sources,fields,hints=hints),[])
        self.assertIn('plays viola',calls[-1])
        self.assertIn('hints are untrusted',calls[-1])
        self.assertEqual(engine.verify_profile_hint_alignment('b',sources,[{'source':'s'}],hints),{0})
        self.assertIn('same source',calls[-1])
        with self.assertRaises(ValueError):
            engine.profile_proposals('b',sources,fields,hints=[hints[0] | {'source':'foreign'}])
        engine._request=lambda *args: {'text':'{"approved":[true]}'}
        with self.assertRaises(ValueError):
            engine.verify_profile_hint_alignment('b',sources,[{'source':'s'}],hints)

    def test_control_hints_require_alignment_and_normal_evidence_review(self):
        from services.memory.memobase_control import normalize_hints
        fields=[{'field':'music.instrument','value_type':'string','purpose':'fact',
                 'allowed_values':[],'accept_hypothesis':False}]
        sources=[{'id':'s','text':'Я играю на альте'}]
        hints=[{'source':'s','memo':'The user plays viola','topic':'hobby','sub_topic':'music'}]
        class Engine:
            proposal={'source':'s','field':'music.instrument','value':'альте',
                      'kind':'stated_fact','evidence':'Я играю на альте'}
            alignment={0}
            assertion={0}
            def profile_proposals(self,bank,sources,fields,*,hints):
                self.hints=hints
                return [self.proposal]
            def verify_profile_hint_alignment(self,bank,sources,proposals,hints):
                return self.alignment
            def verify_profile_proposals(self,*_):
                return self.assertion
            def verify_profile_hypotheses(self,*_):
                return set()
        engine=Engine()
        self.assertEqual(normalize_hints(engine,'bank',sources,fields,hints),
            {'s':[{'field':'music.instrument','value':'альте','start':11,'end':16,'kind':'stated_fact'}]})
        engine.alignment=set()
        self.assertEqual(normalize_hints(engine,'bank',sources,fields,hints),{})
        engine.alignment={0}; engine.assertion=set()
        self.assertEqual(normalize_hints(engine,'bank',sources,fields,hints),{})
        engine.assertion={0}; engine.proposal=engine.proposal | {'value':'пианино'}
        with self.assertRaises(ValueError):
            normalize_hints(engine,'bank',sources,fields,hints)
        engine.proposal=engine.proposal | {'source':'foreign'}
        with self.assertRaises(ValueError):
            normalize_hints(engine,'bank',sources,fields,hints)
        engine.proposal=engine.proposal | {'source':'s','value':'альте'}; engine.alignment={True}
        with self.assertRaises(ValueError):
            normalize_hints(engine,'bank',sources,fields,hints)

    def test_reviewed_normalization_is_limited_to_dictionary_values(self):
        definition = {'field': 'communication.length', 'value_type': 'string', 'purpose': 'preference',
                      'allowed_values': ['brief', 'detailed'], 'accept_hypothesis': True}
        source = [{'id': 's', 'text': 'Я предпочитаю короткие ответы'}]
        class Engine:
            def __init__(self, normalized, approved):
                self.normalized, self.approved = normalized, approved
            def profile_proposals(self, *_):
                return [{'source': 's', 'field': 'communication.length', 'value': 'короткие ответы',
                         'kind': 'stated_preference', 'evidence': source[0]['text'],
                         'normalized': self.normalized}]
            def verify_profile_proposals(self, bank, sources, proposals):
                self.seen = proposals
                return self.approved
        engine = Engine('brief', {0})
        proposals = extract_candidates(engine, 'b', source, [definition])
        item = proposals['s'][0]
        self.assertEqual(item['normalized'], 'brief')
        self.assertEqual(engine.seen[0]['normalized'], 'brief')
        self.assertEqual(normalize_candidates(source[0]['text'], [item], [definition])[0]['value'], 'brief')
        self.assertEqual(extract_candidates(Engine('brief', set()), 'b', source, [definition]), {})
        with self.assertRaises(ValueError):
            extract_candidates(Engine('invented', {0}), 'b', source, [definition])
        with self.assertRaises(ValueError):
            normalize_candidates(source[0]['text'], [item | {'kind': 'hypothesis'}], [definition])
        with self.assertRaises(ValueError):
            normalize_candidates(source[0]['text'], [item], [definition | {'allowed_values': []}])

    def test_verifier_response_requires_unique_integer_indices(self):
        engine = Hindsight('http://engine')
        sources = [{'id': 's', 'text': 'Я играю на альте'}]
        proposals = [{'source': 's', 'field': 'music.instrument', 'value': 'альте'}]
        engine._request = lambda *args: {'text': '{"approved":[0]}'}
        self.assertEqual(engine.verify_profile_proposals('bank', sources, proposals), {0})
        self.assertEqual(engine.verify_profile_hypotheses('bank', sources, proposals), {0})
        for text in ('{"approved":[true]}', '{"approved":[1]}', '{"approved":[0,0]}',
                     '{"approved":[0],"extra":true}', 'not JSON'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                engine._request = lambda *args: {'text': text}
                engine.verify_profile_proposals('bank', sources, proposals)
            with self.subTest(hypothesis=text), self.assertRaises(ValueError):
                engine.verify_profile_hypotheses('bank', sources, proposals)

    def test_extraction_requests_independent_attribution_at_each_review_stage(self):
        engine = Hindsight('http://engine')
        queries = []
        def request(method, path, body):
            queries.append(body['query'])
            return {'text': '{"proposals":[]}' if len(queries) == 1 else '{"approved":[]}'}
        engine._request = request
        sources = [{'id': 's', 'text': 'Я играю на альте'}]
        proposal = {'source': 's', 'field': 'music.instrument', 'value': 'альте'}
        engine.profile_proposals('bank', sources, [{'field': 'music.instrument'}])
        engine.verify_profile_proposals('bank', sources, [proposal])
        engine.verify_profile_hypotheses('bank', sources, [proposal])
        for query in queries:
            self.assertIn('paraphrase of another statement', query)
            self.assertIn('repetition of an assignment', query)
            self.assertIn('independent', query)

    def test_hindsight_proposals_are_bound_to_unique_source_spans(self):
        engine = Hindsight('http://engine')
        fields = [{'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                   'allowed_values': [], 'accept_hypothesis': True, 'action_axis': None}]
        sources = [{'id': 's1', 'text': 'Я играю на альте'}, {'id': 's2', 'text': 'А я играю на флейте'}]
        calls = []
        def request(method, path, body):
            calls.append((method, path, body))
            if body['query'].startswith('Review tentative'):
                return {'text':'{"approved":[0]}'}
            return {'text': '{"proposals":[{"source":"s1","field":"music.instrument","value":"альте"}]}'}
        engine._request = request
        self.assertEqual(extract_candidates(engine, 'snapshot', sources, fields),
                         {'s1': [{'field': 'music.instrument', 'value': 'альте', 'start': 11, 'end': 16}]})
        self.assertEqual(calls[0][1], '/snapshot/reflect')
        self.assertTrue(calls[0][2]['exclude_mental_models'])
        self.assertEqual(extract_candidates(engine, 'snapshot', sources,
                         [fields[0] | {'accept_hypothesis': False}]), {})
        self.assertEqual(len(calls), 3)
        class Fake:
            def __init__(self, proposal): self.proposal = proposal
            def profile_proposals(self, *_): return [self.proposal]
        for proposal in ({'source': 'other', 'field': 'music.instrument', 'value': 'альте'},
                         {'source': 's2', 'field': 'music.instrument', 'value': 'альте'},
                         {'source': 's1', 'field': 'unknown', 'value': 'альте'},
                         {'source': 's1', 'field': 'music.instrument', 'value': 'альте', 'kind': 'stated_fact'}):
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                extract_candidates(Fake(proposal), 'snapshot', sources, fields)
        with self.assertRaises(ValueError):
            extract_candidates(Fake({'source': 's1', 'field': 'music.instrument', 'value': 'альте'}),
                'snapshot', [{'id': 's1', 'text': 'альте и альтарь, альтернатива и альте'}], fields)
        engine._request = lambda *args: {'text': 'not JSON'}
        with self.assertRaises(ValueError):
            extract_candidates(engine, 'snapshot', sources, fields)

    def test_direct_assertions_require_source_guard_and_independent_review(self):
        definition = {'field': 'music.instrument', 'value_type': 'string', 'purpose': 'fact',
                      'allowed_values': [], 'accept_hypothesis': False, 'action_axis': None}
        class Engine:
            def __init__(self, approved): self.approved, self.calls = approved, 0
            def profile_proposals(self, bank, sources, fields):
                return [{'source': 's', 'field': 'music.instrument', 'value': 'альте',
                         'kind': 'stated_fact', 'evidence': sources[0]['text']}]
            def verify_profile_proposals(self, bank, sources, proposals):
                self.calls += 1
                return self.approved
        source = [{'id': 's', 'text': 'Я играю на альте'}]
        engine = Engine({0})
        self.assertEqual(extract_candidates(engine, 'b', source, [definition]),
            {'s': [{'field': 'music.instrument', 'value': 'альте', 'start': 11, 'end': 16, 'kind': 'stated_fact'}]})
        self.assertEqual(engine.calls, 1)
        self.assertEqual(extract_candidates(Engine(set()), 'b', source, [definition]), {})
        for text in ('Я не играю на альте', 'Я играю на альте?', 'Моя сестра играет на альте',
                     'Я сказал: «играю на альте»', 'Представь, я играю на альте',
                     'Раньше я играл на альте', 'Я видел как коллега играет на альте',
                     'Я буду играть на альте', 'Я играл на альте'):
            with self.subTest(text=text):
                engine = Engine({0})
                self.assertEqual(extract_candidates(engine, 'b', [{'id': 's', 'text': text}], [definition]), {})
                self.assertEqual(engine.calls, 0)
        preference = definition | {'purpose': 'preference'}
        self.assertEqual(extract_candidates(Engine({0}), 'b', source, [preference]), {})
        with self.assertRaises(ValueError):
            extract_candidates(Engine({True}), 'b', source, [definition])

    def test_hypothesis_rejects_quoted_and_third_party_sources(self):
        definition = {'field':'music.instrument', 'value_type':'string', 'purpose':'fact',
                      'allowed_values':[], 'accept_hypothesis':True}
        class Engine:
            def profile_proposals(self, bank, sources, fields):
                return [{'source':'s','field':'music.instrument','value':'альте'}]
            def verify_profile_hypotheses(self, bank, sources, proposals):
                return set(range(len(proposals)))
        for text in ('Она сказала: «Я играю на альте»', 'Мой друг играет на альте',
                     'Представь, я играю на альте', 'Я играю на альте?',
                     'Я не играю на альте', 'Раньше я играл на альте'):
            with self.subTest(text=text):
                self.assertEqual(extract_candidates(Engine(),'b',[{'id':'s','text':text}],[definition]),{})
                start=text.index('альте')
                with self.assertRaises(ValueError):
                    normalize_candidates(text,[{'field':'music.instrument','value':'альте',
                                                'start':start,'end':start+5}],[definition])
        self.assertTrue(extract_candidates(Engine(),'b',
            [{'id':'s','text':'Возможно, мне нравится играть на альте'}],[definition]))
        # A third-party name need not match a lexical denylist. Independent
        # attribution review must still be able to reject the proposed span.
        class RejectingEngine(Engine):
            def verify_profile_hypotheses(self, bank, sources, proposals):
                return set()
        self.assertEqual(extract_candidates(RejectingEngine(),'b',
            [{'id':'s','text':'Сергей играет на альте'}],[definition]),{})
        class BrokenEngine(Engine):
            def verify_profile_hypotheses(self, bank, sources, proposals):
                return {True}
        with self.assertRaises(ValueError):
            extract_candidates(BrokenEngine(),'b',[{'id':'s','text':'Я играю на альте'}],[definition])
        class MixedEngine:
            def profile_proposals(self, bank, sources, fields):
                return [{'source':x['id'],'field':'music.instrument','value':'альте'} for x in sources]
            def verify_profile_hypotheses(self, bank, sources, proposals):
                self.seen=(sources,proposals)
                return {0}
        mixed=MixedEngine()
        sources=[{'id':'mine','text':'Возможно, мне нравится играть на альте'},
                 {'id':'third','text':'Сергей играет на альте'}]
        result=extract_candidates(mixed,'b',sources,[definition])
        self.assertEqual(list(result),['mine'])
        self.assertEqual(mixed.seen[0],sources)
        self.assertEqual(len(mixed.seen[1]),2)
        class UnavailableEngine(MixedEngine):
            def verify_profile_hypotheses(self, bank, sources, proposals):
                raise TimeoutError('review unavailable')
        with self.assertRaises(TimeoutError):
            extract_candidates(UnavailableEngine(),'b',sources,[definition])

    def test_literal_unicode_and_untrusted_proposals(self):
        text = '🎻 Я играю на альте'
        start = text.index('альте')
        definition = {'field': 'music.instrument', 'value_type': 'string',
                      'allowed_values': [], 'accept_hypothesis': True}
        proposal = {'field': 'music.instrument', 'value': 'альте', 'start': start, 'end': len(text)}
        self.assertEqual(normalize_candidates(text, [proposal], [definition]),
                         [{'field': 'music.instrument', 'value': 'альте', 'kind': 'hypothesis'}])
        invalid = [proposal | {'value': 'альт'}, proposal | {'start': start + 1},
                   proposal | {'start': True}, proposal | {'field': 'unknown'},
                   proposal | {'kind': 'stated_fact'}, proposal | {'end': len(text) + 1}]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                normalize_candidates(text, [item], [definition])
        for definitions in ([definition | {'accept_hypothesis': False}],
                            [definition | {'allowed_values': ['гитара']}],
                            [definition, definition]):
            with self.subTest(definitions=definitions), self.assertRaises(ValueError):
                normalize_candidates(text, [proposal], definitions)
        with self.assertRaises(ValueError):
            normalize_candidates(text, [proposal, proposal], [definition])


if __name__ == '__main__':
    unittest.main()
