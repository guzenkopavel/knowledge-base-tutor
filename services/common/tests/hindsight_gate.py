# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["fastembed==0.9.1"]
# ///
"""Test-only OpenRouter relay with a controllable pause before model I/O."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import time
import urllib.error
from urllib.request import Request
from http.server import ThreadingHTTPServer
from threading import Lock

parser = argparse.ArgumentParser()
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--control', type=Path, required=True)
parser.add_argument('--gateway', type=Path, required=True)
args = parser.parse_args()
spec = importlib.util.spec_from_file_location('pilot_gateway', args.gateway)
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)
gateway.MODEL = os.environ.get('HINDSIGHT_RACE_MODEL', gateway.MODEL)
upstream = gateway.urlopen
free_only = os.environ.get('HINDSIGHT_FREE_ONLY') == '1'
if free_only:
    if not gateway.MODEL.endswith(':free'):
        raise ValueError('free-only mode requires an explicit free model ID')
    with upstream('https://openrouter.ai/api/v1/models', timeout=20) as response:
        models = json.load(response)['data']
    model = next((item for item in models if item.get('id') == gateway.MODEL), None)
    prices = model.get('pricing', {}) if model else {}
    if not prices or any(float(value or 0) != 0 for value in prices.values()
                         if isinstance(value, (str, int, float))):
        raise ValueError('free-only model pricing is not zero')


def gated(request, *arguments, **keywords):
    if (getattr(request, 'full_url', '').startswith('https://openrouter.ai/')
            and (args.control / 'armed').exists()):
        (args.control / 'started').touch()
        deadline = time.monotonic() + 180
        while not (args.control / 'release').exists():
            if time.monotonic() >= deadline:
                raise TimeoutError('test gate expired')
            time.sleep(.1)
    try:
        if free_only and getattr(request, 'full_url', '') == gateway.UPSTREAM:
            body = json.loads(request.data)
            if body.get('model') != gateway.MODEL:
                raise ValueError('unexpected free-only model')
            body.pop('models', None)
            body['provider'] = {'allow_fallbacks': False, 'require_parameters': True,
                                'max_price': {'prompt': 0, 'completion': 0, 'request': 0}}
            request = Request(request.full_url, data=json.dumps(body).encode(),
                              headers=dict(request.header_items()), method=request.get_method())
        return upstream(request, *arguments, **keywords)
    except urllib.error.HTTPError as exc:
        if exc.code == 402:
            (args.control / 'provider-payment-required').touch()
        raise


gateway.urlopen = gated


class RaceRelay(gateway.Relay):
    def do_POST(self):
        # Report an actual rejected chat call, not merely the last allowed
        # call: the last one may complete the operation successfully.
        if self.path.endswith('/chat/completions'):
            with self.server.lock:
                exhausted = self.server.remaining == 0
            if exhausted:
                (args.control / 'limit-exhausted').touch()
        super().do_POST()


with ThreadingHTTPServer(('0.0.0.0', args.port), RaceRelay) as server:
    server.authorization = 'Bearer ' + os.environ['PILOT_GATEWAY_TOKEN']
    server.encoder = gateway.TextEmbedding(gateway.ENCODER)
    # Summary generation uses Reflect and may need several model calls after
    # the retained-fact race and consolidation have completed.
    limit = int(os.environ.get('HINDSIGHT_RACE_MAX_CALLS', '24'))
    if not 1 <= limit <= 64:
        raise ValueError('invalid HINDSIGHT_RACE_MAX_CALLS')
    server.remaining = limit
    output_tokens = int(os.environ.get('HINDSIGHT_RACE_MAX_OUTPUT_TOKENS', '4096'))
    if not 128 <= output_tokens <= 4096:
        raise ValueError('invalid HINDSIGHT_RACE_MAX_OUTPUT_TOKENS')
    server.max_output_tokens = output_tokens
    server.lock = Lock()
    server.serve_forever()
