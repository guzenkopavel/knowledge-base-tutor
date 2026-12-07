"""Exercise a commit boundary through real network HTTP and PostgreSQL."""
from datetime import datetime, timezone
import psycopg
import requests

from services.common.identity import PostgresCredentialRegistry
from services.memory.records import write_record

base = 'http://127.0.0.1:8000/v1'


def post(token, path, body, key=None):
    headers = {'Authorization': 'Bearer bootstrap-' + token}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.post(base + path, headers=headers, json=body, timeout=15)
    assert response.status_code == 200, (response.status_code, response.text)
    return response.json()


select = {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}
sessions = {token: post(token, '/sessions', {'client_session': 'commit-boundary-network',
            'select': select}, 'commit-boundary-open') for token in ('a', 'b')}
session = sessions['a']
identity = PostgresCredentialRegistry(lambda: psycopg.connect('')).authenticate('Bearer bootstrap-a')
now = datetime.now(timezone.utc).isoformat()
with psycopg.connect('') as writer:
    with writer.transaction():
        receipt = write_record(writer, identity, session['session_id'], {
            'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
            'fact': {'field': 'network-boundary', 'kind': 'stated_fact', 'value': 'фуксия'},
            'basis': {'inline': {'id': 'network-boundary', 'rev': 1, 'speaker': 'u7',
                'origin': 'form', 'at': now, 'modality': 'text', 'text': 'фуксия'}}}, 'commit-boundary-write')
        with psycopg.connect('') as observer:
            cutoff = observer.execute('SELECT clock_timestamp()').fetchone()[0]
            assert observer.execute('SELECT count(*) FROM memory_records WHERE record_id=%s',
                                    (receipt['record_id'],)).fetchone()[0] == 0
view = {'mode': 'known', 'known_at': cutoff.isoformat()}
recall = {'lookup': {'query': 'фуксия'}, 'purpose': 'direct_answer', 'view': view}
path = '/sessions/' + session['session_id']
assert not post('a', path + '/recall', recall)['hits']
assert not post('a', path + '/recall', recall | {'lookup': {'by_refs': [receipt['source']]}})['hits']
packet = post('a', path + '/context', {'query': 'фуксия', 'purpose': 'direct_answer', 'view': view,
    'turn_id': 'commit-boundary', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})
assert 'фуксия' not in packet['rendered']
live = post('a', path + '/recall', {'lookup': {'query': 'фуксия'}, 'purpose': 'direct_answer'})
assert live['hits']
other = post('b', '/sessions/' + sessions['b']['session_id'] + '/recall', recall)
assert not other['hits']
print('Compose memory: uncommitted fact excluded from historical network reads: OK')
