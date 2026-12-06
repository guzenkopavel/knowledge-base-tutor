"""Real HTTP check of scoped profile notices on a disposable Compose install."""
import json
import os
import urllib.error
import urllib.request

base='http://127.0.0.1:'+os.environ['MEMORY_PORT']+'/v1/'


def post(token,path,body,key):
    request=urllib.request.Request(base+path,data=json.dumps(body).encode(),headers={
        'Authorization':'Bearer '+token,'Content-Type':'application/json','Idempotency-Key':key})
    try:
        with urllib.request.urlopen(request,timeout=10) as response:
            return response.status,json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code,json.load(exc)


body={'user':'u','event_id':'e2','profile_version':2}
status,receipt=post('notice-net-profile','internal/profile-changes',body,'k2')
assert status==200 and receipt['state']=='applied',(status,receipt)
assert post('notice-net-profile','internal/profile-changes',body,'k2')==(200,receipt)
assert post('notice-net-profile','internal/profile-changes',body,'other')[1]['state']=='duplicate'
assert post('notice-net-profile','internal/profile-changes',body | {'profile_version':3},'k2')[1]['code']=='idempotency_conflict'
assert post('notice-net-profile','internal/profile-changes',body | {'user':'other'},'k3')[0]==403
assert post('notice-net-backend','internal/profile-changes',body,'k4')[0]==403
assert post('notice-net-profile','internal/profile-changes',body | {'event_id':'e1','profile_version':1},'k1')[0]==200
print('Memory profile notices: network authorization, reordering and idempotency: OK')
