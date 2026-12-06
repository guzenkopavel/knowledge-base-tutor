"""Commit an actual profile change for the disposable delivery worker."""
import json
import os
import urllib.request

request=urllib.request.Request('http://127.0.0.1:'+os.environ['USER_PROFILE_PORT']+'/v1/users/u2/claims',
    data=json.dumps({'expected_profile_version':0,'input':{
        'fact':{'field':'music.instrument','kind':'stated_fact','value':'альт'},
        'basis':{'type':'setting','form_id':'network'}}},ensure_ascii=False).encode(),
    headers={'Authorization':'Bearer notice-net-backend','Content-Type':'application/json',
             'Idempotency-Key':'network-claim'})
with urllib.request.urlopen(request,timeout=10) as response:
    assert response.status==201 and json.load(response)['profile_version']==1
