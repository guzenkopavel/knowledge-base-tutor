"""Network exercise of independent profile evidence and erasure barriers."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

base = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/users/u9'
state_file = Path(sys.argv[2])
fact = {'field': 'music.instrument', 'kind': 'stated_fact', 'value': 'виолончель'}
form = {'fact': fact, 'basis': {'type': 'setting', 'form_id': 'independent-form'}}
imported = {'fact': fact, 'basis': {'type': 'import', 'import_id': 'network-import',
                                    'item_id': 'independent', 'source_revision': 1}}


def call(path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-c'}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(base + path, headers=headers,
        data=None if body is None else json.dumps(body, ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def view(read_id):
    now = datetime.now(timezone.utc).isoformat()
    body = {'read_id': read_id, 'scope': {'tenant': 'studio', 'user': 'u9', 'persona': 'mira',
        'relation': 'relation-c', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
        'as_of': now, 'known_at': now, 'mode': 'live'}
    status, result = call('/views', body)
    assert status == 200, (status, result)
    return body, result


if sys.argv[1] == 'before':
    status, first = call('/claims', {'expected_profile_version': 0, 'input': form}, 'independent-form')
    assert status == 201 and first['profile_version'] == 1, (status, first)
    state_file.write_text(json.dumps({'first': first}))
elif sys.argv[1] == 'imported':
    state = json.loads(state_file.read_text())
    status, second = call('/claims', {'expected_profile_version': 1, 'input': imported}, 'independent-import')
    assert status == 201 and second['profile_version'] == 2, (status, second)
    body, projection = view('independent-both')
    assert len(projection['features']) == 2 and all(item['value'] == fact['value'] for item in projection['features']), projection
    state.update(second=second, body=body, projection=projection)
    state_file.write_text(json.dumps(state))
elif sys.argv[1] == 'revoked':
    state = json.loads(state_file.read_text())
    status, stale = call('/views', state['body'] | {'profile_snapshot': state['projection']['profile_snapshot']})
    assert status == 409 and stale['code'] == 'stale_context', (status, stale)
    status, owner = call('/claims')
    assert status == 200 and [(item['claim_id'], item['fact']['value']) for item in owner['items']] == [
        (state['first']['claim_id'], fact['value'])], (status, owner)
    body, surviving = view('independent-surviving')
    assert [item['value'] for item in surviving['features']] == [fact['value']], surviving
    status, forgotten = call('/claims/' + state['first']['claim_id'] + '/changes',
        {'action': 'forget', 'expected_profile_version': 3, 'expected_revision': 1}, 'forget-independent')
    assert status == 200 and forgotten['profile_version'] == 4, (status, forgotten)
    status, stale = call('/views', body | {'profile_snapshot': surviving['profile_snapshot']})
    assert status == 409 and stale['code'] == 'stale_context', (status, stale)
    assert view('independent-forgotten')[1]['features'] == []
    status, erased = call('/erasure', {'expected_profile_version': 4}, 'erase-independent')
    assert status == 200 and erased['profile_version'] == 5, (status, erased)
    for old, key in ((form, 'replay-form'), (imported, 'replay-import')):
        status, result = call('/claims', {'expected_profile_version': 5, 'input': old}, key)
        assert status == 422, (status, result)
    new_form = form | {'basis': {'type': 'setting', 'form_id': 'new-independent-form'}}
    status, fresh = call('/claims', {'expected_profile_version': 5, 'input': new_form}, 'new-form')
    assert status == 201 and fresh['profile_version'] == 6, (status, fresh)
    print('Compose User Profile: independent evidence, revocation and erasure barriers: OK')
else:
    raise ValueError('expected before, imported or revoked')
