"""AC-12 over the deployed Profile HTTP API; disposable database only."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

import psycopg
import requests

from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.publish_dictionary import publish_dictionary
from services.user_profile.register_projection import register_projection

app = 'dictionary-pages-' + uuid4().hex[:12]
with psycopg.connect('') as db:
    register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
        'credential': {'sha256': sha256(app.encode()).hexdigest(), 'principal': 'backend',
            'permissions': ['profile.manage', 'profile.write', 'profile.project', 'profile.dictionary'],
            'tenants': ['studio']}})
    register_subject(db, {'app_id':app, 'tenant':'studio', 'principal':'backend', 'user':'u'})
    register_projection(db, {'app_id':app, 'tenant':'studio', 'principal':'backend', 'user':'u',
        'persona':'p', 'relation':'r', 'channel':'web', 'audience':'private', 'scene':None,
        'branch':'main', 'allow_initiative':True})

base = 'http://127.0.0.1:8000/v1'
headers = {'Authorization':'Bearer ' + app}
def call(method, path, body=None, key=None):
    response = requests.request(method, base + path, json=body, timeout=20,
        headers=headers | ({'Idempotency-Key':key} if key else {}))
    return response.status_code, response.json()

for index in range(101):
    status, result = call('POST', '/users/u/claims', {'expected_profile_version':index, 'input':{
        'fact':{'field':'human.interest','value':'topic-' + str(index),'kind':'stated_preference'},
        'qualifier':{'domain':'domain-' + str(index)},
        'basis':{'type':'setting','form_id':'form-' + str(index)}}}, 'claim-' + str(index))
    assert status == 201, (status,result)

now = datetime.now(timezone.utc).isoformat()
request = {'read_id':'pages','scope':{'tenant':'studio','user':'u','persona':'p','relation':'r',
    'channel':'web','audience':'private','scene':None,'branch':'main'},
    'as_of':now,'known_at':now,'mode':'live'}
status, first = call('POST','/users/u/views',request)
assert status == 200 and len(first['features']) == 100 and first['dictionary_revision'] == 1, (status,first)
assert first['next_cursor']
instant = datetime.fromisoformat(now)
interval = request | {'read_id':'interval', 'mode':'between',
    'from':(instant - timedelta(days=1)).isoformat(), 'before':(instant + timedelta(days=1)).isoformat()}
status, interval_view = call('POST', '/users/u/views', interval)
assert status == 200 and len(interval_view['features']) == 100, (status, interval_view)
invalid_interval = {key:value for key,value in interval.items() if key != 'from'}
status, invalid = call('POST', '/users/u/views', invalid_interval | {'read_id':'interval-missing-from'})
assert (status, invalid.get('code')) == (400, 'invalid_request'), (status, invalid)
status, initiative = call('POST','/users/u/views',request | {'read_id':'initiative','purpose':'initiative'})
assert status == 200 and initiative['features'] == [], (status,initiative)
with psycopg.connect('') as db:
    fields = db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current',
                        (app,)).fetchone()[0]
    fields.append({'field':'custom.extra','value_type':'string','allowed_values':[],
                   'purpose':'fact','action_axis':None,'accept_hypothesis':False})
    assert publish_dictionary(db, {'app_id':app,'expected_revision':1,'fields':fields}) == 2
status, second = call('POST','/users/u/views',request | {
    'profile_snapshot':first['profile_snapshot'],'cursor':first['next_cursor']})
assert status == 200 and len(second['features']) == 1 and second['dictionary_revision'] == 1, (status,second)
status, old_dictionary = call('GET','/dictionary?revision=1')
assert status == 200 and old_dictionary['dictionary_revision'] == 1, (status,old_dictionary)
status, fresh = call('POST','/users/u/views',request | {'read_id':'new-dictionary'})
assert status == 200 and fresh['dictionary_revision'] == 2 and len(fresh['features']) == 100, (status,fresh)
status, changed = call('PUT','/users/u/access',{'expected_profile_version':101,'access':{
    'readers':{'mode':'product_policy'},'allow_group':False,'excluded_fields':['human.interest']}},'exclude')
assert status == 200, (status,changed)
status, stale = call('POST','/users/u/views',request | {
    'profile_snapshot':first['profile_snapshot'],'cursor':first['next_cursor']})
assert status == 409 and stale['code'] == 'stale_context', (status,stale)
status, restricted = call('POST','/users/u/views',request | {'read_id':'restricted'})
assert status == 200 and restricted['features'] == [], (status,restricted)
print('Compose AC-12: pinned dictionary pages, initiative restriction and revoked snapshot: OK')
print('Compose User Profile: HTTP interval alias from accepted and required: OK')
