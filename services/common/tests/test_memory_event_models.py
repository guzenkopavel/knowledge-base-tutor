import unittest
from copy import deepcopy

from pydantic import ValidationError

from services.memory.event_models import Append


class EventContractTest(unittest.TestCase):
    def setUp(self):
        self.payload = {
            'write_ref': 'grant1', 'policy_epoch': 1, 'branch_rev': 1,
            'event': {'meta': {'event_id': 'e1', 'turn_id': 't1', 'source_id': 'app:r1',
                'source_rev': 1, 'speaker': 'u7', 'role': 'user', 'origin': 'conversation',
                'at': '2026-12-02T20:10:00+07:00', 'modality': 'text'},
                'data': {'kind': 'message', 'text': 'Привет', 'stage': 'final_input'}},
        }

    def test_event_shapes_and_delivery_service_ref(self):
        Append.model_validate(self.payload)
        value = deepcopy(self.payload)
        value['event']['data'] = {'kind': 'delivery', 'target': {'authority': 'service', 'id': 'app:r1', 'rev': 1},
                                  'confirmed': 'shown', 'prefix_chars': 2}
        Append.model_validate(value)
        value['event']['data']['target']['authority'] = 'client'
        with self.assertRaises(ValidationError):
            Append.model_validate(value)

    def test_rejects_untrusted_or_malformed_metadata(self):
        for change in ({'at': '2026-12-02T20:10:00'}, {'at': 123}, {'at': '1234567890'}, {'source_zone': 'Unknown/Zone'},
                       {'source_zone': None}, {'source_rev': True}, {'role': 'system'}, {'extra': 1}):
            value = deepcopy(self.payload)
            value['event']['meta'].update(change)
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Append.model_validate(value)

    def test_rejects_invalid_attestation(self):
        for attests in (None, {'from_seq': 3, 'through_seq': 2, 'stream': 'web'}):
            with self.subTest(attests=attests), self.assertRaises(ValidationError):
                Append.model_validate(self.payload | {'attests': attests})
