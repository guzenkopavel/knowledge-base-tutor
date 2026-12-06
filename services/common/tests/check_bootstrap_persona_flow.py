"""Network smoke for Agent Profile in two applications on the Compose deployment."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request

BASE='http://127.0.0.1:'+os.environ['AGENT_PROFILE_PORT']+'/v1/personas'

def call(app,path,body=None,key=None,method=None,token=None):
    headers={'Authorization':'Bearer '+(token or 'bootstrap-'+app)}
    if key: headers['Idempotency-Key']=key
    if body is not None: headers['Content-Type']='application/json'
    req=urllib.request.Request(BASE+path,headers=headers,method=method,
        data=None if body is None else json.dumps(body,ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(req,timeout=10) as result: return result.status,json.load(result)
    except urllib.error.HTTPError as error: return error.code,json.load(error)

for app,name in [('a','Мира'),('b','Вера')]:
    card={'name':name,'age_band':'adult','profession':'наставница','domains':['музыка'],
          'tone':{'warmth':'warm','length':'balanced'},'editable':['length']}
    body={'persona_id':'mira','visibility':'tenant','card':card}
    status,made=call(app,'',body,'create')
    assert status==201 and made['revision']==1,made
    variant={'expected_revision':0,'base_revision':1,'overrides':{'length':'compact'}}
    assert call(app,'/mira/variants/mine',variant,'variant','PUT')[0]==200
    forbidden={'expected_revision':1,'base_revision':1,'overrides':{'warmth':'reserved'}}
    status,error=call(app,'/mira/variants/mine',forbidden,'forbidden','PUT')
    assert (status,error.get('code'))==(422,'invalid_value'),(status,error)
    concurrent={'expected_revision':1,'base_revision':1,'overrides':{'length':'compact'}}
    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes=list(executor.map(lambda key: call(app,'/mira/variants/mine',concurrent,key,'PUT'),
                                   ('parallel-1','parallel-2')))
    assert sorted(status for status,_ in outcomes)==[200,409],outcomes
    assert next(body for status,body in outcomes if status==409)['code']=='version_conflict',outcomes
    if app=='a':
        assert call(app,'/mira/variants/a-only',variant,'a-only','PUT')[0]==200
        status,foreign=call(app,'/mira/resolve',{'variant_id':'mine'},token='bootstrap-a-other')
        assert status==404,(status,foreign)
        status,other=call(app,'/mira/variants/mine',
            {'expected_revision':0,'base_revision':1,'overrides':{'length':'detailed'}},
            'other-variant','PUT',token='bootstrap-a-other')
        assert status==200,other
        status,other=call(app,'/mira/resolve',{'variant_id':'mine'},token='bootstrap-a-other')
        assert status==200 and other['card']['tone']['length']=='detailed',(status,other)
        status,original=call(app,'/mira/resolve',{'variant_id':'mine'})
        assert status==200 and original['card']['tone']['length']=='compact',(status,original)
    status,published=call(app,'/mira/versions',{'expected_revision':1,'card':card | {'name':name+' 2'}},'publish')
    assert status==201 and published['revision']==2,published
    status,effective=call(app,'/mira/resolve',{'variant_id':'mine'})
    assert status==200 and effective['card']['name']==name and effective['card']['tone']['length']=='compact',effective
    if app=='b':
        status,foreign=call(app,'/mira/resolve',{'variant_id':'a-only'})
        assert status==404,(status,foreign)
status,retired=call('a','/mira/retirement',{'expected_revision':2},'retire')
assert status==200 and retired['state']=='retired',retired
assert call('a','/mira/resolve',{'variant_id':'mine'})[0]==404
assert call('b','/mira/resolve',{'variant_id':'mine'})[1]['card']['name']=='Вера'
print('Compose Agent Profile network flow: pinned variants, retirement and application isolation: OK')
