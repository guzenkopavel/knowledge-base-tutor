"""Network check of pinned dictionary pages across an operator publication."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

base = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1'
state_file = Path(sys.argv[2])


def call(path, body=None, key=None, method=None):
    headers = {'Authorization': 'Bearer bootstrap-c'}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(base + path, method=method, headers=headers,
        data=None if body is None else json.dumps(body,ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(request,timeout=10) as response:
            return response.status,json.load(response)
    except urllib.error.HTTPError as error:
        return error.code,json.load(error)


if sys.argv[1] == 'before':
    for index in range(101):
        body = {'expected_profile_version':index, 'input': {'fact': {'field':'human.interest',
            'value':'topic-'+str(index),'kind':'stated_preference'}, 'qualifier':{'domain':'d'+str(index)},
            'basis':{'type':'setting','form_id':'network-form-'+str(index)}}}
        status,result=call('/users/u8/claims',body,'network-claim-'+str(index))
        assert status==201,(status,result)
    status,result=call('/users/u8/claims',{'expected_profile_version':101,'input':{
        'fact':{'field':'human.length','value':'compact','kind':'stated_preference'},
        'basis':{'type':'setting','form_id':'network-length'}}},'network-length')
    assert status==201,(status,result)
    now=datetime.now(timezone.utc).isoformat()
    request={'read_id':'network-pages','scope':{'tenant':'studio','user':'u8','persona':'mira',
        'relation':'relation-c','channel':'web','audience':'private','scene':None,'branch':'main'},
        'as_of':now,'known_at':now,'mode':'live'}
    status,first=call('/users/u8/views',request)
    assert status==200 and len(first['features'])==100 and first['dictionary_revision']==2 and first['next_cursor'],(status,first)
    expiry_request=request | {'read_id':'network-expiry'}
    status,expiry=call('/users/u8/views',expiry_request)
    assert status==200 and len(expiry['features'])==100 and expiry['next_cursor'],(status,expiry)
    status,continuation=call('/users/u8/views',expiry_request | {
        'profile_snapshot':expiry['profile_snapshot'],'cursor':expiry['next_cursor']})
    assert status==200 and len(continuation['features'])==2,(status,continuation)
    state_file.write_text(json.dumps({'request':request,'first':first,'expiry':expiry}))
elif sys.argv[1] == 'expired':
    state=json.loads(state_file.read_text())
    request=state['request'] | {'read_id':'network-expiry'}
    expiry=state['expiry']
    status,result=call('/users/u8/views',request | {'profile_snapshot':expiry['profile_snapshot'],
        'cursor':expiry['next_cursor']})
    assert status==409 and result['code']=='stale_context',(status,result)
    now=datetime.now(timezone.utc).isoformat()
    status,fresh=call('/users/u8/views',request | {'read_id':'network-after-expiry',
        'as_of':now,'known_at':now})
    assert status==200 and len(fresh['features'])==100 and fresh['profile_version']==102,(status,fresh)
    print('Compose User Profile: expired snapshot rejected, fresh view available: OK')
elif sys.argv[1] == 'after':
    state=json.loads(state_file.read_text())
    request,first=state['request'],state['first']
    continuation=request | {'profile_snapshot':first['profile_snapshot'],'cursor':first['next_cursor']}
    status,second=call('/users/u8/views',continuation)
    assert status==200 and len(second['features'])==2 and second['dictionary_revision']==2,(status,second)
    status,old=call('/dictionary?revision=2')
    assert status==200 and old['dictionary_revision']==2,(status,old)
    status,fresh=call('/users/u8/views',request | {'read_id':'network-new-dictionary'})
    assert status==200 and fresh['dictionary_revision']==3 and [item['field'] for item in fresh['features']]==['human.length'],(status,fresh)
    status,access=call('/users/u8/access',{'expected_profile_version':102,'access':{
        'readers':{'mode':'product_policy'},'allow_group':False,'excluded_fields':['human.length']}},
        'network-exclude',method='PUT')
    assert status==200,(status,access)
    status,stale=call('/users/u8/views',continuation)
    assert status==409 and stale['code']=='stale_context',(status,stale)
    now=datetime.now(timezone.utc).isoformat()
    status,excluded=call('/users/u8/views',request | {'read_id':'network-excluded',
        'as_of':now,'known_at':now})
    assert status==200 and not any(item['field']=='human.length' for item in excluded['features']),(status,excluded)
    print('Compose User Profile: pinned dictionary pages and revocation: OK')
else:
    raise ValueError('expected before, expired or after')
