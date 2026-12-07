import copy
from pathlib import Path
import unittest

from pydantic import ValidationError
import yaml

from services.memory.gateway_models import GatewayRequest
from services.common.tests.change_paths import memory_api_change


class GatewayModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        with (memory_api_change(root) / 'openapi.yaml').open() as source:
            cls.examples = yaml.safe_load(source)['components']['examples']

    def example(self, name):
        return copy.deepcopy(self.examples[name]['value'])

    def test_contract_examples_and_private_extension_removed(self):
        for name in ('Transit', 'SelectiveStream', 'GatewayReadOnly'):
            with self.subTest(name=name):
                value = self.example(name)
                request = GatewayRequest.model_validate(value)
                expected = {k: v for k, v in value.items() if k != 'memory'}
                self.assertEqual(request.upstream_body(), expected)

    def test_unsupported_or_ambiguous_requests_are_rejected(self):
        base = self.example('SelectiveStream')
        bad = []
        bad.append(base | {'tools': []})
        request = copy.deepcopy(base); request['messages'][1]['content'] = [{'type': 'text', 'text': 'x'}]; bad.append(request)
        request = copy.deepcopy(base); request['memory']['inputs'][0]['index'] = 2; bad.append(request)
        request = copy.deepcopy(base); request['memory']['inputs'] *= 2; bad.append(request)
        request = copy.deepcopy(base); request['memory']['inputs'][0]['index'] = 0; bad.append(request)
        request = copy.deepcopy(base); request['memory']['inputs'][0]['meta']['role'] = 'persona'; bad.append(request)
        request = copy.deepcopy(base); request['memory']['output']['meta']['role'] = 'user'; bad.append(request)
        request = copy.deepcopy(base); request['memory']['capture'] = 'off'; bad.append(request)
        request = copy.deepcopy(base); del request['memory']['write_ref']; bad.append(request)
        request = copy.deepcopy(base); request['memory']['inputs'][0]['selected'] = 1; bad.append(request)
        request = copy.deepcopy(base); request['memory']['client_packet_id'] = None; bad.append(request)
        request = self.example('GatewayReadOnly'); request['memory']['client_packet_id'] = 'other'; bad.append(request)
        request = self.example('Transit'); request['memory'] = None; bad.append(request)
        for request in bad:
            with self.subTest(request=request), self.assertRaises(ValidationError):
                GatewayRequest.model_validate(request)

    def test_capture_never_implicitly_includes_the_message_history(self):
        value = self.example('SelectiveStream')
        request = GatewayRequest.model_validate(value)
        self.assertEqual([message.content for _, message in request.captured_inputs()],
                         [value['messages'][1]['content']])
        self.assertTrue(request.capture_output())
        value['memory']['inputs'][0]['selected'] = False
        value['memory']['output']['selected'] = False
        request = GatewayRequest.model_validate(value)
        self.assertEqual(request.captured_inputs(), [])
        self.assertFalse(request.capture_output())
        value['memory']['capture'] = 'all'
        request = GatewayRequest.model_validate(value)
        self.assertEqual([message.content for _, message in request.captured_inputs()],
                         [value['messages'][1]['content']])
        self.assertTrue(request.capture_output())
        request = GatewayRequest.model_validate(self.example('Transit'))
        self.assertEqual(request.captured_inputs(), [])
        self.assertFalse(request.capture_output())
