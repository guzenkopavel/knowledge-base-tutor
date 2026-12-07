"""AC-15 subset: shared service addresses, same local IDs and independent owners."""
from datetime import datetime, timezone
import hashlib
import sys
import time
import psycopg
import requests
from services.common.register import register

apps=('multiapp-a','multiapp-b')
phase=sys.argv[1]
if phase in ('memory','profile','agent'):
    with psycopg.connect('') as db:
        for app in apps:
            config={'memory_mode':'standard','profile_integration':True,
                    'embeddings':{'enabled':True,'profile_enabled':True,'model_revision':'minilm',
                                  'dimensions':384}} if phase=='memory' else {}
            perms={'memory':['session.open','memory.write_explicit','memory.search','memory.context','context.read'],
                   'profile':['profile.write','profile.erase','profile.project','profile.manage'],
                   'agent':['persona.author','persona.publish_tenant','persona.read','persona.customize']}[phase]
            register(db,{'app_id':app,'config_revision':1,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                              'permissions':perms,'tenants':['studio']}})
            if phase=='memory':
                from services.memory.register_contact import register_contact
                for channel in ('web','telegram'):
                    register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                        'persona':'mira','relation':'r','channel':channel,'audience':'private',
                        'speakers':[{'role':'user','id':'u'}]})
            else:
                from services.common.register_subject import register_subject
                register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
                if phase=='profile':
                    from services.user_profile.register_projection import register_projection
                    for channel in ('web','telegram'):
                        register_projection(db,{'app_id':app,'tenant':'studio','principal':'backend',
                            'user':'u','persona':'mira','relation':'r','channel':channel,'audience':'private',
                            'scene':None,'branch':'main','allow_initiative':True})
    sys.exit(0)

base={'memory':'http://127.0.0.1:8000/v1','profile':'http://user-profile:8000/v1',
      'agent':'http://agent-profile:8000/v1'}
def call(service,app,path,body=None,key=None,method='POST'):
    response=requests.request(method,base[service]+path,json=body,timeout=20,headers={
        'Authorization':'Bearer '+app} | ({'Idempotency-Key':key} if key else {}))
    return response.status_code,response.json()
def accepted(service,app,path,body,key=None,method='POST',status=200):
    code,result=call(service,app,path,body,key,method)
    assert code==status,(service,app,path,code,result)
    return result

opened={}; refs={}; packets={}; claims_by_app={}
now=datetime.now(timezone.utc).isoformat()
for app,value,name in ((apps[0],'compact','Мира'),(apps[1],'detailed','Вера')):
    claim=accepted('profile',app,'/users/u/claims',{'expected_profile_version':0,'input':{
        'fact':{'field':'human.length','kind':'stated_preference','value':value},
        'basis':{'type':'setting','form_id':'same-form'}}},'same-key',status=201)
    claims_by_app[app]=claim['claim_id']
    if app==apps[1]:
        changes='/users/u/claims/'+claim['claim_id']+'/changes'
        accepted('profile',app,changes,{'action':'set_mention','expected_profile_version':1,
            'expected_revision':1,'initiative':'allow'},'allow-initiative')
        instant=datetime.now(timezone.utc).isoformat()
        view={'read_id':'before-deny','scope':{'tenant':'studio','user':'u','persona':'mira',
              'relation':'r','channel':'web','audience':'private','scene':None,'branch':'main'},
              'as_of':instant,'known_at':instant,'mode':'live','purpose':'initiative'}
        allowed=accepted('profile',app,'/users/u/views',view)
        assert any(x['field']=='human.length' and x['value']==value and x['use']=='may_ask'
                   for x in allowed['features']),allowed
        accepted('profile',app,changes,{'action':'set_mention','expected_profile_version':2,
            'expected_revision':2,'initiative':'deny'},'deny-initiative')
        code,stale=call('profile',app,'/users/u/views',view | {'profile_snapshot':allowed['profile_snapshot']})
        assert code==409 and stale['code']=='stale_context',(code,stale)
        instant=datetime.now(timezone.utc).isoformat()
        fresh=view | {'read_id':'after-deny','as_of':instant,'known_at':instant}
        assert accepted('profile',app,'/users/u/views',fresh)['features']==[]
        direct=accepted('profile',app,'/users/u/views',fresh | {'read_id':'direct-after-deny','purpose':'direct_answer'})
        assert any(x['field']=='human.length' and x['value']==value for x in direct['features']),direct
    card={'name':name,'age_band':'adult','profession':'собеседник','domains':['музыка'],
          'tone':{'warmth':'warm','length':'balanced'},'editable':['length']}
    accepted('agent',app,'/personas',{'persona_id':'mira','visibility':'tenant','card':card},'same-key',status=201)
    for channel in ('web','telegram'):
        opened[app,channel]=accepted('memory',app,'/sessions',{'client_session':'same-session-'+channel,
            'select':{'user':'u','persona':'mira','channel':channel,'audience':'private'}},'same-key-'+channel)
    session=opened[app,'web']; path='/sessions/'+session['session_id']
    text='Я учусь играть на виолончели' if app==apps[0] else 'Я учусь играть на альте'
    fact_body={'op':'remember','area':'relation','write_ref':session['write_ref'],
        'fact':{'field':'topic','kind':'stated_fact','value':text},'basis':{'inline':{
            'id':'same-source','rev':1,'speaker':'u','origin':'form','at':now,'modality':'text',
            'text':text}}}
    fact=accepted('memory',app,path+'/commands',fact_body,'same-key')
    assert accepted('memory',app,path+'/commands',fact_body,'same-key')==fact
    refs[app]=fact['source']
    accepted('memory',app,path+'/commands',{'op':'remember','area':'relation','write_ref':session['write_ref'],
        'fact':{'field':'address','kind':'stated_preference','value':'ты' if app==apps[0] else 'вы'},
        'basis':{'inline':{'id':'same-contract','rev':1,'speaker':'u','origin':'form',
                            'at':now,'modality':'text','text':'обращение'}}},'same-contract')
    for channel in ('web','telegram'):
        path='/sessions/'+opened[app,channel]['session_id']
        packet=accepted('memory',app,path+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'},'turn_id':'turn-'+channel},'context-'+channel)
        typed=accepted('memory',app,path+'/turn-inputs',{'turn_id':'turn-'+channel,'packet_id':packet['packet_id']})
        assert any(x.get('field')=='human.length' and x.get('value')==value for x in typed['inputs']),typed
        assert any(x.get('field')=='address' and x.get('value')==('ты' if app==apps[0] else 'вы')
                   for x in typed['inputs']),typed
        packets[app,channel]=packet

assert claims_by_app[apps[0]] != claims_by_app[apps[1]], claims_by_app
assert refs[apps[0]]['id'] != refs[apps[1]]['id'], refs
for channel in ('web','telegram'):
    assert opened[apps[0],channel]['session_id'] != opened[apps[1],channel]['session_id']
    assert packets[apps[0],channel]['packet_id'] != packets[apps[1],channel]['packet_id']

# Two optional profile fields make the ordering observable. The remaining
# checks on A use the resulting third profile version for erasure.
for version, field, value in ((1, 'human.interest', 'классическая музыка'),
                              (2, 'human.choice_criterion', 'астрономия')):
    accepted('profile',apps[0],'/users/u/claims',{'expected_profile_version':version,'input':{
        'fact':{'field':field,'kind':'stated_preference','value':value},
        'basis':{'type':'setting','form_id':'interest-'+str(version)}}},'interest-'+str(version),status=201)

deadline=time.monotonic()+90
while time.monotonic()<deadline:
    with psycopg.connect('') as db:
        count=db.execute('''SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id
          WHERE j.app_id=ANY(%s) AND j.source_id=ANY(%s)''',(list(apps),[refs[a]['id'] for a in apps])).fetchone()[0]
    if count==2:
        break
    time.sleep(1)
else:
    raise AssertionError('both synthetic sources were not embedded')
with psycopg.connect('') as db:
    for text in ('Я учусь играть на виолончели','Я учусь играть на альте'):
        assert not db.execute("""SELECT to_tsvector('russian',%s) @@
          websearch_to_tsquery('russian',%s)""",(text,'Какой струнный инструмент я изучаю?')).fetchone()[0]
semantic_anchors={}
for app in apps:
    other=next(a for a in apps if a!=app)
    path='/sessions/'+opened[app,'web']['session_id']
    result=accepted('memory',app,path+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[refs[other]]}})
    assert result['hits']==[],result
    semantic=accepted('memory',app,path+'/recall',{'purpose':'direct_answer',
        'lookup':{'query':'Какой струнный инструмент я изучаю?'}})
    found={item['evidence']['ref']['id'] for item in semantic['hits']}
    assert refs[app]['id'] in found and refs[other]['id'] not in found,semantic
    anchor=accepted('memory',app,path+'/context',{'purpose':'direct_answer',
        'budget':{'tokens':2048,'encoding':'o200k_base'},'turn_id':'semantic-anchor'})
    semantic_anchors[app]=anchor['packet_id']
    anchored=accepted('memory',app,path+'/recall',{'purpose':'direct_answer','turn_id':'semantic-anchor',
        'anchor_packet_id':anchor['packet_id'],'lookup':{'query':'Какой струнный инструмент я изучаю?'}})
    found={item['evidence']['ref']['id'] for item in anchored['hits']}
    assert refs[app]['id'] in found and refs[other]['id'] not in found,anchored
    assert anchored['clock']['as_of']==anchor['clock']['as_of'],anchored
    if app==apps[0]:
        with psycopg.connect('') as db:
            config=db.execute('SELECT config FROM applications WHERE app_id=%s',(app,)).fetchone()[0]
            config['embeddings']['min_similarity']=0.99
            register(db,{'app_id':app,'config_revision':2,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                              'permissions':['session.open','memory.write_explicit','memory.search','memory.context','context.read'],
                              'tenants':['studio']}})
        anchor=accepted('memory',app,path+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'},'turn_id':'semantic-anchor'})
        semantic_anchors[app]=anchor['packet_id']
        optional=[block for block in anchor['blocks'] if block['area']=='profile' and block['use']!='apply_silently']
        assert len(optional)==2,optional
        query=optional[-1]['text']
        continued=accepted('memory',app,path+'/context',{'purpose':'direct_answer','turn_id':'semantic-anchor',
            'anchor_packet_id':anchor['packet_id'],'query':query,
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        ordered=[block for block in continued['blocks'] if block['area']=='profile' and block['use']!='apply_silently']
        assert len(ordered)==2 and ordered[0]['text']==query,(optional,ordered)
        assert continued['clock']['as_of']==anchor['clock']['as_of'],continued
        with psycopg.connect('') as db:
            known_at=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        view={'mode':'known','known_at':known_at}
        historical=accepted('memory',app,path+'/context',{'purpose':'direct_answer','turn_id':'profile-history',
            'view':view,'budget':{'tokens':2048,'encoding':'o200k_base'}})
        old_optional=[block for block in historical['blocks'] if block['area']=='profile' and block['use']!='apply_silently']
        assert len(old_optional)==2,old_optional
        history_query=old_optional[-1]['text']
        history_next=accepted('memory',app,path+'/context',{'purpose':'direct_answer','turn_id':'profile-history',
            'view':view,'anchor_packet_id':historical['packet_id'],'query':history_query,
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        history_order=[block for block in history_next['blocks'] if block['area']=='profile' and block['use']!='apply_silently']
        assert len(history_order)==2 and history_order[0]['text']==history_query,(old_optional,history_order)
        assert history_next['clock']['as_of']==historical['clock']['as_of'],history_next
code, before_other = call('profile',apps[1],'/users/u/claims',None,None,'GET')
assert code == 200, (code,before_other)
accepted('profile',apps[0],'/users/u/erasure',{'expected_profile_version':3},'erase')
path='/sessions/'+opened[apps[0],'web']['session_id']
code,stale=call('memory',apps[0],path+'/recall',{'purpose':'direct_answer','turn_id':'semantic-anchor',
    'anchor_packet_id':semantic_anchors[apps[0]],'lookup':{'query':'Какой струнный инструмент я изучаю?'}})
assert code==409 and stale['code']=='stale_context',(code,stale)
accepted('agent',apps[0],'/personas/mira/retirement',{'expected_revision':1},'retire')
assert call('agent',apps[0],'/personas/mira/resolve',{},None)[0]==404
code,card=call('agent',apps[1],'/personas/mira/resolve',{},None)
assert code==200 and card['card']['name']=='Вера',(code,card)
code,claims=call('profile',apps[1],'/users/u/claims',None,None,'GET')
assert code==200 and claims['items'][0]['fact']['value']=='detailed',(code,claims)
assert claims['profile_version']==before_other['profile_version'],(before_other,claims)
for channel in ('web','telegram'):
    first_path='/sessions/'+opened[apps[0],channel]['session_id']
    first=accepted('memory',apps[0],first_path+'/context',{'purpose':'direct_answer',
        'budget':{'tokens':2048,'encoding':'o200k_base'},'turn_id':'erased-'+channel},'erased-'+channel)
    first_inputs=accepted('memory',apps[0],first_path+'/turn-inputs',
        {'turn_id':'erased-'+channel,'packet_id':first['packet_id']})
    assert any(x.get('field')=='address' and x.get('value')=='ты' for x in first_inputs['inputs']),first_inputs
    assert not any(x.get('field')=='human.length' for x in first_inputs['inputs']),first_inputs
    path='/sessions/'+opened[apps[1],channel]['session_id']
    hit=accepted('memory',apps[1],path+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[refs[apps[1]]]}})
    assert hit['hits'] and 'альт' in str(hit['hits']),hit
    semantic=accepted('memory',apps[1],path+'/recall',{'purpose':'direct_answer',
        'lookup':{'query':'Какой струнный инструмент я изучаю?'}})
    found={item['evidence']['ref']['id'] for item in semantic['hits']}
    assert refs[apps[1]]['id'] in found and refs[apps[0]]['id'] not in found,semantic
    packet=accepted('memory',apps[1],path+'/context',{'purpose':'direct_answer',
        'budget':{'tokens':2048,'encoding':'o200k_base'},'turn_id':'after-'+channel},'after-'+channel)
    typed=accepted('memory',apps[1],path+'/turn-inputs',{'turn_id':'after-'+channel,'packet_id':packet['packet_id']})
    assert any(x.get('field')=='human.length' and x.get('value')=='detailed' for x in typed['inputs']),typed
    assert any(x.get('field')=='address' and x.get('value')=='вы' for x in typed['inputs']),typed
print('Partial AC-15: two apps, semantic isolation, profile erasure and persona retirement: OK')
