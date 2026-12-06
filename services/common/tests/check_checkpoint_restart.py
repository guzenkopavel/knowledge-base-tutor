"""Store a closed prefix and an open tool call, then verify them after restart."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'
state_file = Path(sys.argv[2])


def request(path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-a'}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, headers=headers,
        data=None if body is None else json.dumps(body, ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def ok(path, body, key):
    status, result = request(path, body, key)
    assert status == 200, (status, result)
    return result


if sys.argv[1] == 'before':
    opened = ok('/sessions', {'client_session': 'checkpoint-restart', 'select': {'user': 'u7',
        'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'checkpoint-open')
    sid = opened['session_id']
    base_event = {'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'],
                  'branch_rev': opened['stamp']['branch_rev']}
    now = datetime.now(timezone.utc).isoformat()
    def append(id_, turn, speaker, role, data):
        event = {'meta': {'event_id': id_, 'source_id': id_, 'source_rev': 1, 'turn_id': turn,
            'speaker': speaker, 'role': role, 'origin': 'conversation', 'at': now, 'modality': 'text'}, 'data': data}
        return ok('/sessions/' + sid + '/events', base_event | {'event': event}, id_)
    append('checkpoint-message', 't1', 'u7', 'user', {'kind': 'message', 'stage': 'final_input', 'text': 'Привет'})
    end = append('checkpoint-end', 't1', 'app', 'agent', {'kind': 'turn_end'})
    tool = append('checkpoint-tool', 't2', 'mira', 'persona',
                  {'kind': 'tool_call', 'call_id': 'pending-call', 'name': 'lookup', 'arguments': '{}'})
    compacted = ok('/sessions/' + sid + '/compact', {'mode': 'stored', 'if_version': tool['stamp']['version'],
        'max_through_seq': end['seq'], 'keep_recent_turns': 0, 'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}, 'compact')
    assert compacted['summary']['through_seq'] == end['seq'] and compacted['open_calls'][0]['source'] == tool['source'], compacted
    append('checkpoint-tail', 't2', 'u7', 'user',
           {'kind':'message','stage':'final_input','text':'Хвост после сводки'})
    state_file.write_text(json.dumps({'session': sid, 'checkpoint': compacted['checkpoint_id'],
                                      'summary': compacted['summary'], 'open_calls': compacted['open_calls']}))
elif sys.argv[1] == 'after':
    saved = json.loads(state_file.read_text())
    status, current = request('/sessions/' + saved['session'] + '/state?' + urllib.parse.urlencode({'checkpoint_id': saved['checkpoint']}))
    assert status == 200 and current['summary'] == saved['summary'] and current['open_calls'] == saved['open_calls'], (status, current)
    known = datetime.now(timezone.utc).isoformat()
    context = {'purpose': 'direct_answer', 'checkpoint_id': saved['checkpoint'],
               'view': {'mode': 'known', 'known_at': known},
               'budget': {'tokens': 1024, 'encoding': 'o200k_base'}}
    status, historical = request('/sessions/' + saved['session'] + '/context', context)
    assert status == 200 and 'Пользователь начал разговор' in historical['rendered'], (status, historical)
    assert 'Хвост после сводки' in historical['rendered'], (status, historical)
    for view in ({'mode':'at','valid_at':'2020-01-01T00:00:00Z'},
                 {'mode':'between','from':'2020-01-01T00:00:00Z','before':'2021-01-01T00:00:00Z'}):
        status, historical = request('/sessions/' + saved['session'] + '/context', context | {'view':view})
        assert status == 200 and 'Пользователь начал разговор' in historical['rendered'], (status, historical)
        assert 'даты слов' in historical['instructions'], historical
    status, stale = request('/sessions/' + saved['session'] + '/context', context | {'checkpoint_id':'missing'})
    assert status == 409 and stale['code'] == 'stale_context', (status, stale)
    status, too_small = request('/sessions/' + saved['session'] + '/state?' + urllib.parse.urlencode(
        {'checkpoint_id': saved['checkpoint'], 'budget_tokens': 1}))
    assert status == 422 and too_small['code'] == 'budget_too_small', (status, too_small)
    status, stale = request('/sessions/' + saved['session'] + '/state?checkpoint_id=missing')
    assert status == 409 and stale['code'] == 'stale_context', (status, stale)
    print('Memory HTTP restart: checkpoint, closed prefix and open tool call: OK')
else:
    raise ValueError('unknown phase')
