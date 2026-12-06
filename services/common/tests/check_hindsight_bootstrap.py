"""Exercise bank persistence without invoking any model."""
import json
import sys
import time
from urllib.request import Request, urlopen

base = 'http://hindsight:8888'
if sys.argv[1] == 'create':
    request = Request(base + '/v1/default/banks/bootstrap-check', data=b'{}',
                      headers={'Content-Type': 'application/json'}, method='PUT')
    with urlopen(request, timeout=15) as response:
        assert 200 <= response.status < 300
elif sys.argv[1] == 'verify':
    for attempt in range(60):
        try:
            with urlopen(base + '/v1/default/banks', timeout=3) as response:
                document = json.load(response)
            assert 'bootstrap-check' in json.dumps(document)
            break
        except (OSError, ValueError):
            time.sleep(1)
    else:
        raise RuntimeError('Hindsight did not recover')
else:
    raise ValueError('expected create or verify')
