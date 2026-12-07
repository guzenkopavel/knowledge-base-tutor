"""Check persisted compact boundaries over HTTP across a real container restart."""
from datetime import datetime, timezone
import json
import os
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'


def request(path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-a'}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = Request(base + path, headers=headers,
                  data=None if body is None else json.dumps(body).encode())
    try:
        with urlopen(req, timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def post(path, body, key):
    status, result = request(path, body, key)
    assert status == 200, (path, status, result)
    return result


if sys.argv[1] == 'prepare':
    opened = post('/sessions', {'client_session': 'ac03-locked', 'select': {'user': 'u7',
        'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'ac03-open')
    sid = opened['session_id']
    write = {'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'],
             'branch_rev': opened['stamp']['branch_rev']}

    def append(name, turn, role, speaker, data):
        meta = {'event_id': name, 'source_id': name, 'source_rev': 1, 'turn_id': turn,
                'role': role, 'speaker': speaker, 'origin': 'conversation',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'}
        return post('/sessions/' + sid + '/events', write | {'event': {'meta': meta, 'data': data}}, name)

    first = append('ac03-first', 't1', 'user', 'u7',
                   {'kind': 'message', 'stage': 'final_input', 'text': 'AC03_FORGOTTEN_SOURCE'})
    end = append('ac03-end', 't1', 'agent', 'app', {'kind': 'turn_end'})
    tail = append('ac03-tail', 't2', 'user', 'u7',
                  {'kind': 'message', 'stage': 'final_input', 'text': 'Next question'})
    call = append('ac03-call', 't2', 'persona', 'mira',
                  {'kind': 'tool_call', 'call_id': 'lookup', 'name': 'search', 'arguments': '{}'})
    second_call = append('ac03-call-two', 't2', 'persona', 'mira',
                  {'kind': 'tool_call', 'call_id': 'lookup-two', 'name': 'search', 'arguments': '{}'})
    compacted = post('/sessions/' + sid + '/compact', {'mode': 'stored',
        'if_version': second_call['stamp']['version'], 'max_through_seq': second_call['seq'], 'keep_recent_turns': 0,
        'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}, 'ac03-compact')
    assert compacted['summary']['through_seq'] == end['seq'], compacted
    assert 'AC03_FORGOTTEN_SOURCE' in json.dumps(compacted['summary']), compacted
    assert [row['seq'] for row in compacted['tail']] == [tail['seq'], call['seq'], second_call['seq']], compacted
    assert [row['source'] for row in compacted['open_calls']] == [call['source'], second_call['source']], compacted
    with open(sys.argv[2], 'w') as output:
        json.dump({'sid': sid, 'summary': compacted['summary'], 'checkpoint': compacted['checkpoint_id'],
                   'calls': [call['source'], second_call['source']], 'first': first['source'],
                   'version': second_call['stamp']['version']}, output)
    print('AC-03: closed turn compacted; parallel open tools remain in tail')
elif sys.argv[1] == 'verify':
    with open(sys.argv[2]) as input_file:
        saved = json.load(input_file)
    path = '/sessions/' + saved['sid'] + '/state'
    checkpoint = '?' + urlencode({'checkpoint_id': saved['checkpoint']})
    status, resumed = request(path + checkpoint)
    assert status == 200 and resumed['summary'] == saved['summary'], (status, resumed)
    assert [row['source'] for row in resumed['open_calls']] == saved['calls'], resumed
    status, small = request(path + checkpoint + '&budget_tokens=1')
    assert (status, small['code']) == (422, 'budget_too_small'), (status, small)
    post('/sessions/' + saved['sid'] + '/commands', {'op': 'forget', 'area': 'relation',
        'if_version': saved['version'], 'target': {'source': saved['first']}}, 'ac03-forget')
    status, stale = request(path + checkpoint)
    assert (status, stale['code']) == (409, 'stale_context'), (status, stale)
    status, fresh = request(path)
    assert status == 200 and 'AC03_FORGOTTEN_SOURCE' not in json.dumps(fresh), (status, fresh)
    assert [row['source'] for row in fresh['open_calls']] == saved['calls'], fresh
    print('AC-03: container restarted, checkpoint restored, budget and revocation enforced')
else:
    raise SystemExit('expected prepare or verify')
