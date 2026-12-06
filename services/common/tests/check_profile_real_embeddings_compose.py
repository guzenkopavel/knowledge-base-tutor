"""Read a confirmed extracted profile through the real local embedding model.

Called after check_extraction_compose.py created the worker-c profile fixture.
"""
import hashlib

import psycopg
import requests

from services.common.register import register

app = 'worker-c'
token = 'worker-c-semantic-reader'
credential = {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
              'tenants': ['studio'], 'permissions': ['session.open', 'memory.search']}
with psycopg.connect('', autocommit=True) as db:
    revision, config = db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                  (app,)).fetchone()
    assert not config.get('embeddings', {}).get('profile_enabled'), config
    register(db, {'app_id': app, 'config_revision': revision, 'config': config,
                  'tenants': ['studio'], 'credential': credential})

base = 'http://127.0.0.1:8000/v1'
headers = {'Authorization': 'Bearer ' + token}


def post(path, body, key=None):
    response = requests.post(base + path, headers=headers | ({'Idempotency-Key': key} if key else {}),
                             json=body, timeout=40)
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


def session(key):
    return post('/sessions', {'client_session': 'profile-semantic-check', 'select': {'user': 'u',
        'persona': 'p', 'channel': 'web', 'audience': 'private'}}, key)['session_id']


sid = session('profile-semantic-open')
query = {'purpose': 'direct_answer', 'filters': {'area': 'profile'},
         'lookup': {'query': 'Какой струнный музыкальный инструмент я изучаю?'}}
lexical = post('/sessions/' + sid + '/recall', query)
assert not lexical['hits'], lexical
with psycopg.connect('', autocommit=True) as db:
    updated = dict(config, embeddings={'enabled': True, 'profile_enabled': True,
        'model_revision': 'minilm', 'dimensions': 384, 'min_similarity': 0.3})
    register(db, {'app_id': app, 'config_revision': revision + 1, 'config': updated,
                  'tenants': ['studio'], 'credential': credential})
sid = session('profile-semantic-reopen')
result = post('/sessions/' + sid + '/recall', query)
assert len(result['hits']) == 1 and result['hits'][0]['area'] == 'profile', result
assert result['hits'][0]['evidence']['origin'] == 'profile_view' and 'альт' in result['hits'][0]['text'], result
print('Partial AC-08: actual MiniLM finds the confirmed profile fact where lexical search found none: OK')
