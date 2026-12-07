"""Check Hindsight operation receipts and persistent retirement across cold restore."""
import os
import sys
import time

import requests

from services.memory.engine_queue import _opaque
from services.memory.hindsight import Hindsight
from services.memory.hindsight_fence import retire_snapshot

root = 'http://hindsight:8888/v1/default/banks'
phase = sys.argv[1]
bank = _opaque('bank-', ['volume-test', 'tenant', 'user', 'persona', '', 'main'])
document = _opaque('doc-', ['volume-test', 'source', 1])
operation = 'b5736c10-3353-46f8-8c00-b3efb767c8f0'
retired = 'snap-volume-test'
content_bank = 'snap-volume-content'
content_document = 'retained-volume-content'
content_operation = '76a029d6-dcb8-46e0-bb42-bad5637b0076'
engine = Hindsight('http://hindsight:8888')
if phase == 'create':
    engine.submit(bank, document, operation, 'Synthetic memory for operation receipt restoration.')
    assert engine.operation(bank, operation) != 'not_found'
    assert requests.put(root + '/' + retired, json={}, timeout=20).status_code == 200
    assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], retired)
    assert requests.delete(root + '/' + retired, timeout=20).status_code == 200
    engine.submit_snapshot(content_bank, content_operation, [{'document_id': content_document,
        'content': 'Synthetic accordion practice memory for restoration.'}])
    for _ in range(120):
        state = engine.operation(content_bank, content_operation)
        if state == 'completed':
            break
        if state in ('failed', 'cancelled'):
            raise AssertionError(('retain failed', state))
        time.sleep(1)
    else:
        raise AssertionError(('retain did not complete', state))
    assert content_document in engine.recall_document_ids(content_bank, 'accordion practice')
elif phase == 'verify':
    assert engine.operation(bank, operation) in ('pending', 'queued', 'processing', 'running', 'completed', 'failed')
    assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], retired)
    response = requests.post(root + '/' + retired + '/memories', json={'async': True,
        'operation_id': '7a0e21f2-a316-4e69-bd83-0a6ed77f3ef3',
        'items': [{'document_id': 'late', 'content': 'late synthetic datum'}]}, timeout=20)
    assert response.status_code >= 400, (response.status_code, response.text)
    banks = requests.get(root, timeout=20)
    banks.raise_for_status()
    assert retired not in banks.text
    assert engine.operation(content_bank, content_operation) == 'completed'
    assert content_document in engine.recall_document_ids(content_bank, 'accordion practice')
    print('Hindsight HTTP restored: operation receipt retained; late request rejected by persistent bank fence: OK')
else:
    raise ValueError(phase)
