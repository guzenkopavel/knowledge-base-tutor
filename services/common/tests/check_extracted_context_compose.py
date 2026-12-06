"""Read the confirmed extraction fixture through the deployed Memory HTTP API."""
import hashlib

import psycopg
import requests

from services.common.register import register


app, token = 'worker-c', 'worker-c-context-reader'
with psycopg.connect('') as db:
    revision, config = db.execute('SELECT config_revision, config FROM applications WHERE app_id=%s',
                                  (app,)).fetchone()
    register(db, {'app_id': app, 'config_revision': revision, 'config': config, 'tenants': ['studio'],
        'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
                       'tenants': ['studio'], 'permissions': ['session.open', 'memory.context', 'context.read']}})

base = 'http://127.0.0.1:8000/v1'
headers = {'Authorization': 'Bearer ' + token}


def post(path, body, key):
    response = requests.post(base + path, headers=headers | {'Idempotency-Key': key}, json=body, timeout=20)
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


session = post('/sessions', {'client_session': 'candidate', 'select': {'user': 'u', 'persona': 'p',
    'channel': 'web', 'audience': 'private'}}, 'confirmed-context-open')
path = '/sessions/' + session['session_id']
packet = post(path + '/context', {'purpose': 'direct_answer', 'turn_id': 'confirmed-context',
    'budget': {'tokens': 2048, 'encoding': 'o200k_base'}}, 'confirmed-context-packet')
typed = post(path + '/turn-inputs', {'turn_id': 'confirmed-context', 'packet_id': packet['packet_id']},
             'confirmed-context-inputs')
assert any(item.get('field') == 'music.instrument' and item.get('value') == 'альте'
           for item in typed['inputs']), typed
print('Partial AC-08: confirmed extracted claim reaches Memory turn inputs: OK')
