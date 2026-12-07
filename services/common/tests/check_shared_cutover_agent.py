"""Agent fixtures and checks for the same applications used in Memory cutover."""
import json
import os
import sys
import urllib.error
import urllib.request

base = 'http://127.0.0.1:' + os.environ['AGENT_PROFILE_PORT'] + '/v1'
phase = sys.argv[1]
snapshot_dir = os.environ['CUTOVER_SNAPSHOT_DIR']


def call(app, method, path, body, key=None):
    headers = {'Authorization': 'Bearer ' + app, 'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base + path, method=method, headers=headers,
                                     data=json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


for app, name in [(os.getenv('CUTOVER_APP_A', 'cutover-one'), 'Первая'),
                  (os.getenv('CUTOVER_APP_B', 'cutover-two'), 'Вторая')]:
    if phase == 'seed':
        card = {'name': name, 'age_band': 'adult', 'profession': 'собеседница', 'domains': ['музыка'],
                'tone': {'warmth': 'warm', 'length': 'balanced'}, 'editable': ['length']}
        status, _ = call(app, 'POST', '/personas',
                         {'persona_id': 'p', 'visibility': 'tenant', 'card': card}, 'card')
        assert status == 201, status
        status, _ = call(app, 'PUT', '/personas/p/variants/mine',
                         {'expected_revision': 0, 'base_revision': 1, 'overrides': {'length': 'compact'}}, 'variant')
        assert status == 200, status
        status, _ = call(app, 'POST', '/personas',
                         {'persona_id': 'retired', 'visibility': 'tenant', 'card': card}, 'second-card')
        assert status == 201, status
        status, _ = call(app, 'PUT', '/personas/retired/variants/mine',
                         {'expected_revision': 0, 'base_revision': 1, 'overrides': {'length': 'compact'}},
                         'retired-variant')
        assert status == 200, status
    elif phase == 'snapshot':
        status, original = call(app, 'POST', '/personas/p/resolve', {'variant_id': 'mine'})
        assert status == 200 and original['base_revision'] == 1 and original['variant_revision'] == 1, (status, original)
        status, published = call(app, 'GET', '/personas/p/versions/1', {})
        assert status == 200, (status, published)
        with open(os.path.join(snapshot_dir, app + '.json'), 'x', encoding='utf-8') as output:
            json.dump({'resolved': original, 'published': published}, output, ensure_ascii=False, sort_keys=True)
        status, result = call(app, 'POST', '/personas/retired/resolve', {'variant_id': 'mine'})
        assert (status == 200 and result['card']['name'] == name
                and result['card']['tone']['length'] == 'compact'), (status, result)
    elif phase == 'retire':
        if app == os.getenv('CUTOVER_APP_A', 'cutover-one'):
            status, _ = call(app, 'POST', '/personas/retired/retirement', {'expected_revision': 1}, 'retire')
            assert status == 200, status
    elif phase == 'check':
        with open(os.path.join(snapshot_dir, app + '.json'), encoding='utf-8') as input_file:
            baseline = json.load(input_file)
        status, result = call(app, 'POST', '/personas/p/resolve', {'variant_id': 'mine'})
        assert status == 200 and result['card']['name'] == name, (status, result)
        assert result['card']['tone']['length'] == 'compact', result
        assert result == baseline['resolved'], (app, result, baseline['resolved'])
        status, published = call(app, 'GET', '/personas/p/versions/1', {})
        assert status == 200 and published == baseline['published'], (app, status, published, baseline['published'])
        status, result = call(app, 'POST', '/personas/retired/resolve', {})
        assert status == (404 if app == os.getenv('CUTOVER_APP_A', 'cutover-one') else 200), (app, status, result)
        status, result = call(app, 'POST', '/personas/retired/resolve', {'variant_id': 'mine'})
        assert status == (404 if app == os.getenv('CUTOVER_APP_A', 'cutover-one') else 200), (app, status, result)
        if status == 200:
            assert result['card']['name'] == name and result['card']['tone']['length'] == 'compact', result
        status, result = call(app, 'GET', '/personas/retired/versions/1', {})
        assert status == (404 if app == os.getenv('CUTOVER_APP_A', 'cutover-one') else 200), (app, status, result)
        if app == os.getenv('CUTOVER_APP_A', 'cutover-one'):
            receipts = [call(app, 'POST', '/personas/retired/retirement',
                             {'expected_revision': 1}, 'retire') for _ in range(2)]
            assert receipts[0] == receipts[1] == (200, {'persona_id': 'retired', 'revision': 2,
                                                       'state': 'retired'}), receipts
    else:
        raise ValueError('unknown phase')

if phase == 'snapshot':
    print('Agent Profile: both applications resolve the card before retirement and cutover: OK')
elif phase == 'check':
    print('Agent Profile: complete pinned card and published revision survive; retirement and neighbour remain fenced: OK')
