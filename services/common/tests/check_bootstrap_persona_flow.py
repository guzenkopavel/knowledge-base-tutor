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
    for invalid in (body | {'persona_id':'bad-age','card':card | {'age_band':['adult']}},
                    body | {'persona_id':'bad-visibility','visibility':['tenant']}):
        status,error=call(app,'',invalid,'invalid-enumeration-'+invalid['persona_id'])
        assert (status,error.get('code'))==(400,'invalid_request'),(status,error)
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
    next_card=card | {'name':name+' 2', 'editable': [] if app=='a' else ['length']}
    status,published=call(app,'/mira/versions',{'expected_revision':1,'card':next_card},'publish')
    assert status==201 and published['revision']==2,published
    status,catalog=call(app,'')
    assert status==200 and any(item['persona_id']=='mira' and item['name']==name+' 2'
                               for item in catalog['items']),(status,catalog)
    status,versions=call(app,'/mira/versions')
    assert status==200 and [item['revision'] for item in versions['items']]==[1,2],(status,versions)
    status,variants=call(app,'/mira/variants')
    assert status==200 and any(item['variant_id']=='mine' and item['base_revision']==1
                               for item in variants['items']),(status,variants)
    status,effective=call(app,'/mira/resolve',{'variant_id':'mine'})
    assert status==200 and effective['card']['name']==name and effective['card']['tone']['length']=='compact',effective
    if app=='a':
        forbidden_rebase={'expected_revision':2,'base_revision':2,'overrides':{'length':'compact'}}
        status,error=call(app,'/mira/variants/mine',forbidden_rebase,'forbidden-rebase','PUT')
        assert (status,error.get('code'))==(422,'invalid_value'),(status,error)
        status,unchanged=call(app,'/mira/resolve',{'variant_id':'mine'})
        assert status==200 and unchanged['base_revision']==1 and unchanged['variant_revision']==2,unchanged
        status,rebased=call(app,'/mira/variants/mine',
            {'expected_revision':2,'base_revision':2,'overrides':{}},'allowed-rebase','PUT')
        assert status==200 and rebased['base_revision']==2 and rebased['revision']==3,rebased
        status,effective=call(app,'/mira/resolve',{'variant_id':'mine','expected_variant_revision':3})
        assert status==200 and effective['base_revision']==2 and effective['card']['name']==name+' 2',effective
        assert effective['card']['tone']['length']=='balanced',effective
    if app=='b':
        status,foreign=call(app,'/mira/resolve',{'variant_id':'a-only'})
        assert status==404,(status,foreign)
status,retired=call('a','/mira/retirement',{'expected_revision':2},'retire')
assert status==200 and retired['state']=='retired',retired
assert call('a','/mira/resolve',{'variant_id':'mine'})[0]==404
assert call('a','/mira/versions/1')[0]==404
assert call('a','/mira/versions/2')[0]==404
assert call('b','/mira/resolve',{'variant_id':'mine'})[1]['card']['name']=='Вера'
print('Compose Agent Profile network flow: pinned variants, retirement and application isolation: OK')
print('Agent Profile: explicit rebase validates the new base editable fields: OK')
print('Agent Profile: public catalog, versions and own variants returned through HTTP: OK')
