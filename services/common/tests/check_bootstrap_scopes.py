import json
import os
import sys
import urllib.error
import urllib.request


def get(url, token):
    try:
        request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None


for service, name in [('memory', 'MEMORY_PORT'), ('user-profile', 'USER_PROFILE_PORT'), ('agent-profile', 'AGENT_PROFILE_PORT')]:
    url = 'http://127.0.0.1:' + os.environ[name] + '/_internal/scope-check?user=u7'
    if sys.argv[1] == 'before':
        for app in ('a', 'b'):
            status, result = get(url, 'bootstrap-' + app)
            assert status == 200, (service, status)
            assert (result['app_id'], result['tenant'], result['user']) == (app, 'studio', 'u7'), result
            assert result['max_jobs'] == (1 if app == 'a' else 3), result
            assert result['memory_mode'] == ('standard' if app == 'a' else 'read-previous'), result
            if service == 'memory':
                assert result['relation'] == 'relation-' + app, result
            if service == 'user-profile':
                dictionary_url = 'http://127.0.0.1:' + os.environ[name] + '/v1/dictionary'
                status, dictionary = get(dictionary_url, 'bootstrap-' + app)
                assert status == 200 and dictionary['dictionary_revision'] == 1, (status, dictionary)
                assert any(field['field'] == 'music.instrument' for field in dictionary['fields']), dictionary
            assert get(url.replace('u7', 'unbound'), 'bootstrap-' + app)[0] == 403
        assert get(url, 'unknown')[0] == 401
    else:
        assert get(url, 'bootstrap-a')[0] == 401
        status, result = get(url, 'bootstrap-a-rotated')
        assert status == 200 and result['app_id'] == 'a', (service, status, result)
        assert get(url, 'bootstrap-b')[0] == 200
print('Compose scoped applications: ' + sys.argv[1] + ': OK')
