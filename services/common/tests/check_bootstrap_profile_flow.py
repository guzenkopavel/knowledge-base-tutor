"""Network smoke for explicitly entered profile data in two applications."""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/users/u7'


def call(app, suffix, body=None, key=None, method=None):
    headers = {'Authorization': 'Bearer bootstrap-' + app}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(BASE + suffix, method=method, headers=headers,
        data=None if body is None else json.dumps(body, ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


for app, value in [('a', 'альт'), ('b', 'фортепиано')]:
    body = {'expected_profile_version': 0, 'input': {'fact': {'field': 'music.instrument',
        'value': value, 'kind': 'stated_fact'}, 'basis': {'type': 'setting', 'form_id': 'same-form'}}}
    status, receipt = call(app, '/claims', body, 'same-key')
    assert status == 201 and receipt['profile_version'] == 1 and receipt['state'] == 'active', receipt
    status, page = call(app, '/claims')
    assert status == 200 and [item['fact']['value'] for item in page['items']] == [value], page
    now = datetime.now(timezone.utc).isoformat()
    view = {'read_id': 'projection-smoke', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira',
        'relation': 'relation-' + app, 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
        'as_of': now, 'known_at': now, 'mode': 'live'}
    status, projection = call(app, '/views', view)
    assert status == 200 and [feature['value'] for feature in projection['features']] == [value], projection
    access = {'expected_profile_version': 1, 'access': {'readers': {'mode': 'allowlist', 'personas': []},
        'allow_group': False, 'excluded_fields': ['music.instrument']}}
    status, changed = call(app, '/access', access, 'same-key', method='PUT')
    assert status == 200 and changed['profile_version'] == 2, changed
    assert call(app, '/access')[1] == changed
    view['profile_snapshot'] = projection['profile_snapshot']
    assert call(app, '/views', view)[0] == 409
    change_path = '/claims/' + receipt['claim_id'] + '/changes'
    replacement = {'action': 'replace', 'expected_profile_version': 2, 'expected_revision': 1,
        'input': {'fact': {'field': 'music.instrument', 'value': 'гитара', 'kind': 'stated_fact'},
                  'basis': {'type': 'setting', 'form_id': 'second-form'}}}
    status, fixed = call(app, change_path, replacement, 'replace')
    assert status == 200 and fixed['profile_version'] == 3, fixed
    assert call(app, '/claims')[1]['items'][0]['fact']['value'] == 'гитара'
    status, forgotten = call(app, change_path, {'action': 'forget', 'expected_profile_version': 3,
                             'expected_revision': fixed['revision']}, 'forget')
    assert status == 200 and forgotten['state'] == 'forgotten', forgotten
    assert call(app, '/claims')[1]['items'] == []
    body['expected_profile_version'] = 4
    assert call(app, '/claims', body, 'old-form-again')[0] == 422
    status, erased = call(app, '/erasure', {'expected_profile_version': 4}, 'erase')
    assert status == 200 and erased['state'] == 'erased' and erased['profile_version'] == 5, erased
    body['expected_profile_version'] = 5
    assert call(app, '/claims', body, 'old-form-after-erasure')[0] == 422
    body['input']['basis']['form_id'] = 'new-form'
    assert call(app, '/claims', body, 'new-form-after-erasure')[0] == 201
    assert call(app, '/access')[1]['access']['readers'] == {'mode': 'allowlist', 'personas': []}

candidate = {'expected_profile_version': 0, 'input': {'fact': {'field': 'human.interest',
    'value': 'compact', 'kind': 'hypothesis'}, 'basis': {'type': 'setting', 'form_id': 'candidate-form'}}}
status, receipt = call('c', '/claims', candidate, 'candidate')
assert status == 201 and receipt['state'] == 'candidate', (status, receipt)
now = datetime.now(timezone.utc).isoformat()
view = {'read_id': 'candidate-network', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira',
    'relation': 'relation-c', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
    'as_of': now, 'known_at': now, 'mode': 'live'}
status, snapshot = call('c', '/views', view)
assert status == 200 and not snapshot['features'], (status, snapshot)
path = '/claims/' + receipt['claim_id'] + '/changes'
confirmation = {'action': 'confirm', 'expected_profile_version': 1, 'expected_revision': 1}
status, confirmed = call('c', path, confirmation, 'confirm')
assert status == 200 and confirmed['state'] == 'active', (status, confirmed)
assert call('c', path, confirmation, 'confirm')[1] == confirmed
assert call('c', '/views', view | {'profile_snapshot': snapshot['profile_snapshot']})[0] == 409
now = datetime.now(timezone.utc).isoformat()
status, current = call('c', '/views', view | {'read_id': 'confirmed-network', 'as_of': now, 'known_at': now})
assert status == 200 and [(x['value'], x['use']) for x in current['features']] == [('compact', 'on_request')], (status, current)
length = {'expected_profile_version': 2, 'input': {'fact': {'field': 'human.length',
    'value': 'compact', 'kind': 'stated_preference'}, 'basis': {'type': 'setting', 'form_id': 'length-form'}}}
status, result = call('c', '/claims', length, 'length')
assert status == 201, (status, result)
now = datetime.now(timezone.utc).isoformat()
status, current = call('c', '/views', view | {'read_id': 'closed-actions-network', 'as_of': now, 'known_at': now})
assert status == 200 and {x['field']: x['use'] for x in current['features']} == {
    'human.length': 'apply_silently', 'human.interest': 'on_request'}, (status, current)
timed = {'action':'replace','expected_profile_version':3,'expected_revision':1,
    'input':{'fact':{'field':'human.length','value':'compact','kind':'stated_preference',
                     'when':{'precision':'unknown'}},
             'basis':{'type':'setting','form_id':'unresolved-time'}}}
status, changed = call('c','/claims/'+result['claim_id']+'/changes',timed,'unresolved-time')
assert status == 200, (status, changed)
now = datetime.now(timezone.utc).isoformat()
status, current = call('c','/views',view | {'read_id':'unresolved-time-network','as_of':now,'known_at':now})
assert status == 200 and [x['field'] for x in current['features']] == ['human.interest'], (status,current)
timed['expected_profile_version'] = 4
timed['expected_revision'] = changed['revision']
timed['input']['fact'] = {'field':'human.length','value':'compact','kind':'stated_preference',
                          'effective_until':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()}
timed['input']['basis']['form_id'] = 'expired-time'
status, changed = call('c','/claims/'+result['claim_id']+'/changes',timed,'expired-time')
assert status == 200, (status,changed)
new = {'expected_profile_version':5,'input':{'fact':{'field':'human.length','value':'detailed',
       'kind':'stated_preference'},'basis':{'type':'setting','form_id':'lasting-length'}}}
status, changed = call('c','/claims',new,'lasting-length')
assert status == 201 and changed['state'] == 'disputed', (status,changed)
status, owner = call('c','/claims?state=disputed')
assert status == 200 and owner['items'] == [], (status,owner)
status, owner = call('c','/claims?state=active')
assert status == 200 and {item['fact']['value'] for item in owner['items']} == {
    'compact','detailed'}, (status,owner)
now = datetime.now(timezone.utc).isoformat()
status, current = call('c','/views',view | {'read_id':'expired-conflict-network','as_of':now,'known_at':now})
assert status == 200 and {x['field']:x['value'] for x in current['features']} == {
    'human.length':'detailed','human.interest':'compact'}, (status,current)
goal = {'expected_profile_version':6,'input':{'fact':{'field':'human.goal','value':'изучить астрономию',
    'kind':'hypothesis'},'basis':{'type':'setting','form_id':'goal-candidate'}}}
status,candidate=call('c','/claims',goal,'goal-candidate')
assert status==201 and candidate['state']=='candidate', (status,candidate)
status,confirmed=call('c','/claims/'+candidate['claim_id']+'/changes',
    {'action':'confirm','expected_profile_version':7,'expected_revision':1},'goal-confirm')
assert status==200 and confirmed['state']=='active', (status,confirmed)
now=datetime.now(timezone.utc).isoformat()
status,current=call('c','/views',view | {'read_id':'confirmed-goal-network','as_of':now,'known_at':now})
assert status==200 and any(item['field']=='human.goal' and item['value']=='изучить астрономию'
                           and item['use']=='on_request' for item in current['features']), (status,current)
print('Compose User Profile network flow: claims, correction, forget, erasure, candidate confirmation and isolation: OK')
