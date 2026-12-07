import os
import unittest
from unittest.mock import patch

from services.memory.fresh_corrections import matching_records


class FreshCorrectionMatchingTest(unittest.TestCase):
    def test_only_explicit_current_corrections_are_sent_and_ranked(self):
        config = {'embeddings': {'enabled': True, 'fresh_corrections_enabled': True,
                                 'model_revision': 'example', 'dimensions': 2, 'min_similarity': 0.8}}
        def item(record, revision, source, value, kind='stated_fact'):
            return {'record_id': record, 'record_rev': revision, 'source_status': source,
                    'fact': {'field': 'instrument', 'kind': kind, 'value': value},
                    'basis': [{'excerpt': 'must never be sent'}]}
        records = [item('first', 1, 'explicit', 'old'), item('corrected', 2, 'explicit', 'альт'),
                   item('other', 2, 'explicit', 'гитара'), item('inferred', 2, 'inference', 'hidden'),
                   item('preference', 2, 'explicit', 'short', 'stated_preference')]
        with patch.dict(os.environ, {'MEMORY_EMBEDDINGS_URL': 'http://test', 'MEMORY_EMBEDDINGS_KEY': 'secret'}), \
             patch('services.memory.fresh_corrections.Embeddings') as provider:
            provider.return_value.embed_many.return_value = [[1, 0], [1, 0], [0, 1]]
            self.assertEqual(matching_records(config, 'музыкальный инструмент', records), {'corrected'})
            texts, model, dimensions = provider.return_value.embed_many.call_args.args
            self.assertEqual((model, dimensions), ('example', 2))
            self.assertEqual(len(texts), 3)
            self.assertNotIn('must never be sent', str(texts))
            self.assertNotIn('hidden', str(texts))
            self.assertNotIn('old', str(texts))
            provider.return_value.embed_many.side_effect = OSError('unavailable')
            self.assertEqual(matching_records(config, 'музыкальный инструмент', records), set())

    def test_disabled_invalid_and_constrained_requests_fail_closed(self):
        config = {'embeddings': {'enabled': True, 'fresh_corrections_enabled': True,
                                 'model_revision': 'example', 'dimensions': 2}}
        item = {'record_id': 'r', 'record_rev': 2, 'source_status': 'explicit',
                'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'альт'}}
        with patch.dict(os.environ, {'MEMORY_EMBEDDINGS_URL': 'http://test', 'MEMORY_EMBEDDINGS_KEY': 'secret'}), \
             patch('services.memory.fresh_corrections.Embeddings') as provider:
            for query in ('"музыкальный инструмент"', 'музыка -гитара', 'гитара OR альт'):
                self.assertEqual(matching_records(config, query, [item]), set())
            self.assertEqual(matching_records({'embeddings': config['embeddings'] | {'min_similarity': True}},
                                              'music', [item]), set())
            self.assertEqual(matching_records({'embeddings': config['embeddings'] | {'fresh_corrections_enabled': False}},
                                              'music', [item]), set())
            provider.assert_not_called()

    def test_large_history_is_processed_in_bounded_batches(self):
        config = {'embeddings': {'enabled': True, 'fresh_corrections_enabled': True,
                                 'model_revision': 'example', 'dimensions': 2}}
        records = [{'record_id': str(i), 'record_rev': 2, 'source_status': 'explicit',
                    'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': str(i)}}
                   for i in range(129)]
        with patch.dict(os.environ, {'MEMORY_EMBEDDINGS_URL': 'http://test', 'MEMORY_EMBEDDINGS_KEY': 'secret'}), \
             patch('services.memory.fresh_corrections.Embeddings') as provider:
            provider.return_value.embed_many.side_effect = lambda texts, *_: [[1, 0]] * len(texts)
            self.assertEqual(matching_records(config, 'music', records), {str(i) for i in range(129)})
            self.assertEqual([len(call.args[0]) for call in provider.return_value.embed_many.call_args_list], [129, 2])
