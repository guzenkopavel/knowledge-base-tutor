from copy import deepcopy
import unittest

from pydantic import ValidationError

from services.memory.fact_models import Fact, Remember


class FactContractTest(unittest.TestCase):
    def test_explicit_form_and_subject_time(self):
        value = {'op': 'remember', 'area': 'relation', 'write_ref': 'grant1',
                 'fact': {'field': 'rehearsal_date', 'value': '2026-12-03', 'kind': 'reported_plan',
                          'when': {'precision': 'day', 'date': '2026-12-03', 'zone': 'Asia/Novosibirsk'},
                          'outcome': 'planned'},
                 'basis': {'inline': {'id': 'app:f1', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                           'at': '2026-12-02T19:00:00+07:00', 'modality': 'structured', 'text': 'Репетиция завтра'}}}
        command = Remember.model_validate(value)
        self.assertEqual(command.fact.when.date.isoformat(), '2026-12-03')
        self.assertEqual(command.model_dump(mode='json', by_alias=True, exclude_none=True)['basis']['inline']['id'], 'app:f1')
        invalid = deepcopy(value)
        invalid['basis']['inline']['at'] = '2026-12-02T19:00:00'
        with self.assertRaises(ValidationError):
            Remember.model_validate(invalid)

    def test_time_boundaries_and_strict_scalars(self):
        fact = {'field': 'reply_length', 'value': 'short', 'kind': 'stated_preference'}
        valid = fact | {'effective_at': '2026-12-02T19:00:00+07:00', 'effective_until': '2026-12-02T20:00:00+07:00'}
        Fact.model_validate(valid)
        cases = [fact | {'value': None}, fact | {'value': []}, fact | {'value': float('inf')},
                 fact | {'effective_at': '2026-12-02T19:00:00'},
                 valid | {'effective_until': '2026-12-02T19:00:00+07:00'},
                 fact | {'when': {'precision': 'range', 'from': '2026-12-02T20:00:00Z', 'before': '2026-12-02T20:00:00Z'}},
                 fact | {'when': {'precision': 'day', 'date': '2026-12-03', 'zone': 'Unknown/Zone'}},
                 fact | {'deliver_before': '2026-12-03T20:00:00Z'}, fact | {'outcome': None}]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                Fact.model_validate(value)
