"""Real Hindsight retains across independent application policy changes.

This runs inside the disposable Compose fixture. Embeddings are controlled;
no LLM quality or real profile extraction is claimed by this scenario.
"""
from datetime import datetime, timezone
from hashlib import sha256
import os
import time

import psycopg
import requests

from services.common.register import register, revoke
from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight
from services.memory.register_contact import register_contact


BASE='http://127.0.0.1:8000/v1'
CONTROL='http://hindsight:19999/__control/'
APPS=('fence-policy-a','fence-policy-b')
engine=Hindsight('http://hindsight:8888')


def post(app,path,body,key):
    response=requests.post(BASE+path,json=body,headers={'Authorization':'Bearer '+app,
        'Idempotency-Key':key},timeout=20)
    response.raise_for_status()
    return response.json()


with psycopg.connect('',autocommit=True) as db:
    with db.transaction():
        for app in APPS:
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','allowed_memory_policies':['standard','off'],
                          'max_jobs':1},
                'credential':{'sha256':sha256(app.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','event.write','product.policy','memory.context',
                                   'memory.search','owner.manage','memory.write_explicit'],
                    'tenants':['studio']}})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
    sessions, facts={},{ }
    for app in APPS:
        opened=post(app,'/sessions',{'client_session':'same','select':{'user':'u','persona':'p',
            'channel':'web','audience':'private'}},'same-open')
        sessions[app]=opened
        facts[app]=post(app,'/sessions/'+opened['session_id']+'/commands',{
            'op':'remember','area':'relation','write_ref':opened['write_ref'],
            'fact':{'kind':'stated_fact','field':'symbol','value':app},
            'basis':{'inline':{'id':'same-source','rev':1,'speaker':'u','origin':'form',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'symbol '+app}}},'same-fact')
    while register_outbox(db):
        pass
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE app_id<>ALL(%s)",
               (list(APPS),))
    jobs={}
    for app in APPS:
        jobs[app]=db.execute('''SELECT job_id,bank_id,document_id FROM memory_engine_jobs
          WHERE app_id=%s AND source_id=%s''',(app,facts[app]['source']['id'])).fetchone()
        assert jobs[app]
        engine._request('PUT','/'+jobs[app][1],{})
        engine._request('PATCH','/'+jobs[app][1]+'/config',{'updates':{
            'retain_extraction_mode':'chunks','enable_auto_consolidation':False}})
    requests.post(CONTROL+'hold',timeout=10).raise_for_status()
    try:
        assert run_once(db,engine) and run_once(db,engine)
        for app in APPS:
            assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(jobs[app][0],)).fetchone()==('polling',)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            states=[engine.operation(jobs[app][1],jobs[app][0]) for app in APPS]
            started=requests.get(CONTROL+'status',timeout=10).json()['started']
            if started and all(s in ('pending','processing') for s in states):
                break
            assert all(s not in ('failed','cancelled','completed') for s in states), states
            time.sleep(.2)
        else:
            raise AssertionError('both operations were not in flight: '+str(states))
        a=APPS[0]
        disabled=post(a,'/sessions/'+sessions[a]['session_id']+'/commands',{
            'op':'set_policy','policy_ref':'off','if_version':facts[a]['stamp']['version']},'disable')
        assert disabled['stamp']['policy_epoch']>sessions[a]['stamp']['policy_epoch']
        # The other application remains readable while A is disabled.
        b=APPS[1]
        context=post(b,'/sessions/'+sessions[b]['session_id']+'/context',{'purpose':'direct_answer',
            'query':b,'budget':{'tokens':512,'encoding':'o200k_base'}},'before-release')
        assert b in context['rendered'] and a not in context['rendered']
    finally:
        requests.post(CONTROL+'release',timeout=10).raise_for_status()
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=ANY(%s) AND status<>'cleaned'",
                   ([jobs[a][0],jobs[b][0]],))
        run_once(db,engine)
        states={app:db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(jobs[app][0],)).fetchone()[0]
                for app in APPS}
        if states=={a:'cleaned',b:'published'}:
            break
        time.sleep(.2)
    else:
        raise AssertionError('unexpected terminal Memory states: '+str(states))
    # Verify both the private engine and the application's authorized view.
    assert jobs[a][2] not in engine.recall_document_ids(jobs[a][1],a)
    assert jobs[b][2] in engine.recall_document_ids(jobs[b][1],b)
    context=post(b,'/sessions/'+sessions[b]['session_id']+'/context',{'purpose':'direct_answer',
        'query':b,'budget':{'tokens':512,'encoding':'o200k_base'}},'after-release')
    assert b in context['rendered'] and a not in context['rendered']
    print('real Hindsight: disabling A during retain cleaned A and left B published and readable')
    # Model an existing published document from before authorization
    # generations were recorded. The separate upgrade test applies actual
    # migrations; here the worker must fence and reindex against Hindsight.
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(jobs[b][0],))
    old_job,old_bank,old_document=jobs[b]
    old_operation=db.execute('SELECT operation_id FROM memory_engine_jobs WHERE job_id=%s',(old_job,)).fetchone()[0]
    db.execute('''UPDATE memory_engine_jobs SET scope_grant_generation=NULL,speaker_grant_generation=NULL,
      next_attempt=clock_timestamp() WHERE job_id=%s''',(old_job,))
    from services.memory.engine_queue import published_authority_current
    with db.transaction():
        assert not published_authority_current(db,old_job)
    assert run_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(old_job,)).fetchone()==('cleaned',)
    assert old_document not in engine.recall_document_ids(old_bank,b)
    db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(old_job,))
    assert run_once(db,engine)
    status,new_document,new_operation=db.execute('''SELECT status,document_id,operation_id
      FROM memory_engine_jobs WHERE job_id=%s''',(old_job,)).fetchone()
    assert status=='ready' and new_document!=old_document and new_operation!=old_operation
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(old_job,))
        run_once(db,engine)
        status=db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(old_job,)).fetchone()[0]
        if status=='published':
            break
        time.sleep(.2)
    else:
        raise AssertionError('legacy document was not reindexed: '+status)
    assert old_document not in engine.recall_document_ids(old_bank,b)
    assert new_document in engine.recall_document_ids(old_bank,b)
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''',(old_bank,old_document)).fetchone()==(True,)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(jobs[a][0],)).fetchone()==('cleaned',)
    jobs[b]=(old_job,old_bank,new_document)
    print('real Hindsight: legacy unproven authorization fenced and reindexed with fresh identifiers')
    # Revoking the source author's authority must retire a previously
    # published engine document as well, independently of A's policy.
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id=%s",(jobs[a][0],))
    db.execute("DELETE FROM memory_speaker_grants WHERE app_id=%s AND role='user' AND speaker='u'",(b,))
    db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(jobs[b][0],))
    assert run_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(jobs[b][0],)).fetchone()==('cleaned',)
    assert jobs[b][2] not in engine.recall_document_ids(jobs[b][1],b)
    print('real Hindsight: revoked speaker authority cleaned the published source')
    with db.transaction():
        register_contact(db,{'app_id':b,'tenant':'studio','principal':'backend','user':'u',
            'persona':'p','relation':'r','channel':'web','audience':'private',
            'speakers':[{'role':'user','id':'u'}]})
    db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(jobs[b][0],))
    run_once(db,engine)  # Rearm only after the prior document was fenced and removed.
    status,document,operation=db.execute('''SELECT status,document_id,operation_id
      FROM memory_engine_jobs WHERE job_id=%s''',(jobs[b][0],)).fetchone()
    assert status=='ready' and document!=jobs[b][2] and operation!=jobs[b][0], (status,document,operation)
    assert run_once(db,engine)
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(jobs[b][0],))
        run_once(db,engine)
        status=db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(jobs[b][0],)).fetchone()[0]
        if status=='published':
            break
        time.sleep(.2)
    else:
        raise AssertionError('restored speaker job not republished: '+status)
    assert jobs[b][2] not in engine.recall_document_ids(jobs[b][1],b)
    assert document in engine.recall_document_ids(jobs[b][1],b)
    print('real Hindsight: restored speaker reindexed with a fresh operation and document')

    # Replace the writer's grant while a second real retain is still running.
    second=post(b,'/sessions/'+sessions[b]['session_id']+'/events',{
        'write_ref':sessions[b]['write_ref'],'policy_epoch':sessions[b]['stamp']['policy_epoch'],
        'branch_rev':sessions[b]['stamp']['branch_rev'],'event':{'meta':{'event_id':'second-event',
        'turn_id':'second-turn','source_id':'second-source','source_rev':1,'speaker':'u','role':'user',
        'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
        'data':{'kind':'message','stage':'final_input','text':'fresh-grant-second-source'}}},'second-event')
    while register_outbox(db):
        pass
    second_job,second_bank,old_document,old_operation=db.execute('''SELECT job_id,bank_id,document_id,operation_id
      FROM memory_engine_jobs WHERE source_id=%s''',(second['source']['id'],)).fetchone()
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(second_job,))
    requests.post(CONTROL+'hold',timeout=10).raise_for_status()
    try:
        assert run_once(db,engine)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            state=engine.operation(second_bank,old_operation)
            started=requests.get(CONTROL+'status',timeout=10).json()['started']
            if started and state in ('pending','processing'):
                break
            assert state not in ('failed','cancelled','completed'), state
            time.sleep(.2)
        else:
            raise AssertionError('second retain did not enter the held processing gate')
        with db.transaction():
            db.execute("DELETE FROM memory_speaker_grants WHERE app_id=%s AND role='user' AND speaker='u'",(b,))
            register_contact(db,{'app_id':b,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
    finally:
        requests.post(CONTROL+'release',timeout=10).raise_for_status()
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(second_job,))
        run_once(db,engine)
        status,new_document,new_operation=db.execute('''SELECT status,document_id,operation_id
          FROM memory_engine_jobs WHERE job_id=%s''',(second_job,)).fetchone()
        if status=='published' and new_operation!=old_operation:
            break
        time.sleep(.2)
    else:
        raise AssertionError('second retain was not safely rebuilt: '+str((status,new_document,new_operation)))
    assert new_document!=old_document
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''',(second_bank,old_document)).fetchone()==(True,)
    assert old_document not in engine.recall_document_ids(second_bank,'fresh-grant-second-source')
    assert new_document in engine.recall_document_ids(second_bank,'fresh-grant-second-source')
    print('real Hindsight: replaced in-flight grant fenced old retain and rebuilt under new identifiers')

    # Repeat independently for the scope grant: replacing only its generation
    # must not be masked by an unchanged speaker grant.
    third=post(b,'/sessions/'+sessions[b]['session_id']+'/events',{
        'write_ref':sessions[b]['write_ref'],'policy_epoch':sessions[b]['stamp']['policy_epoch'],
        'branch_rev':sessions[b]['stamp']['branch_rev'],'event':{'meta':{'event_id':'third-event',
        'turn_id':'third-turn','source_id':'third-source','source_rev':1,'speaker':'u','role':'user',
        'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
        'data':{'kind':'message','stage':'final_input','text':'fresh-scope-third-source'}}},'third-event')
    while register_outbox(db):
        pass
    third_job,third_bank,old_document,old_operation=db.execute('''SELECT job_id,bank_id,document_id,operation_id
      FROM memory_engine_jobs WHERE app_id=%s AND source_id=%s''',(b,third['source']['id'])).fetchone()
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(third_job,))
    requests.post(CONTROL+'hold',timeout=10).raise_for_status()
    try:
        assert run_once(db,engine)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            state=engine.operation(third_bank,old_operation)
            started=requests.get(CONTROL+'status',timeout=10).json()['started']
            if started and state in ('pending','processing'):
                break
            assert state not in ('failed','cancelled','completed'), state
            time.sleep(.2)
        else:
            raise AssertionError('third retain did not enter the held processing gate')
        with db.transaction():
            before=db.execute('SELECT grant_generation FROM memory_speaker_grants WHERE app_id=%s AND role=%s AND speaker=%s',
                              (b,'user','u')).fetchone()
            db.execute('UPDATE memory_scope_grants SET grant_generation=gen_random_uuid() WHERE app_id=%s',(b,))
            assert before==db.execute('SELECT grant_generation FROM memory_speaker_grants WHERE app_id=%s AND role=%s AND speaker=%s',
                                      (b,'user','u')).fetchone()
    finally:
        requests.post(CONTROL+'release',timeout=10).raise_for_status()
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(third_job,))
        run_once(db,engine)
        status,new_document,new_operation=db.execute('''SELECT status,document_id,operation_id
          FROM memory_engine_jobs WHERE job_id=%s''',(third_job,)).fetchone()
        if status=='published' and new_operation!=old_operation:
            break
        time.sleep(.2)
    else:
        raise AssertionError('third retain was not safely rebuilt: '+str((status,new_document,new_operation)))
    assert new_document!=old_document
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''',(third_bank,old_document)).fetchone()==(True,)
    assert old_document not in engine.recall_document_ids(third_bank,'fresh-scope-third-source')
    assert new_document in engine.recall_document_ids(third_bank,'fresh-scope-third-source')
    print('real Hindsight: replaced in-flight scope fenced old retain and rebuilt under new identifiers')

    # Exercise the actual operator path: deleting a scope cascades its
    # speaker grants; register_contact recreates both with new generations.
    fourth=post(b,'/sessions/'+sessions[b]['session_id']+'/events',{
        'write_ref':sessions[b]['write_ref'],'policy_epoch':sessions[b]['stamp']['policy_epoch'],
        'branch_rev':sessions[b]['stamp']['branch_rev'],'event':{'meta':{'event_id':'fourth-event',
        'turn_id':'fourth-turn','source_id':'fourth-source','source_rev':1,'speaker':'u','role':'user',
        'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
        'data':{'kind':'message','stage':'final_input','text':'restored-scope-fourth-source'}}},'fourth-event')
    while register_outbox(db):
        pass
    fourth_job,fourth_bank,old_document,old_operation=db.execute('''SELECT job_id,bank_id,document_id,operation_id
      FROM memory_engine_jobs WHERE app_id=%s AND source_id=%s''',(b,fourth['source']['id'])).fetchone()
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(fourth_job,))
    requests.post(CONTROL+'hold',timeout=10).raise_for_status()
    try:
        assert run_once(db,engine)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            state=engine.operation(fourth_bank,old_operation)
            if requests.get(CONTROL+'status',timeout=10).json()['started'] and state in ('pending','processing'):
                break
            assert state not in ('failed','cancelled','completed'), state
            time.sleep(.2)
        else:
            raise AssertionError('fourth retain did not enter the held processing gate')
        with db.transaction():
            old_scope=db.execute('SELECT grant_generation FROM memory_scope_grants WHERE app_id=%s',(b,)).fetchone()[0]
            db.execute('DELETE FROM memory_scope_grants WHERE app_id=%s',(b,))
            assert db.execute('SELECT 1 FROM memory_speaker_grants WHERE app_id=%s',(b,)).fetchone() is None
        denied=requests.post(BASE+'/sessions/'+sessions[b]['session_id']+'/context',
            headers={'Authorization':'Bearer '+b},json={'purpose':'direct_answer',
                'turn_id':'revoked-scope','budget':{'tokens':512,'encoding':'o200k_base'}},timeout=20)
        assert denied.status_code==403,denied.text
        with db.transaction():
            register_contact(db,{'app_id':b,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
            assert db.execute('SELECT grant_generation FROM memory_scope_grants WHERE app_id=%s',(b,)).fetchone()[0]!=old_scope
    finally:
        requests.post(CONTROL+'release',timeout=10).raise_for_status()
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(fourth_job,))
        run_once(db,engine)
        status,new_document,new_operation=db.execute('''SELECT status,document_id,operation_id
          FROM memory_engine_jobs WHERE job_id=%s''',(fourth_job,)).fetchone()
        if status=='published' and new_operation!=old_operation:
            break
        time.sleep(.2)
    else:
        raise AssertionError('restored scope was not safely rebuilt: '+str((status,new_document,new_operation)))
    assert new_document!=old_document
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''',(fourth_bank,old_document)).fetchone()==(True,)
    assert old_document not in engine.recall_document_ids(fourth_bank,'restored-scope-fourth-source')
    assert new_document in engine.recall_document_ids(fourth_bank,'restored-scope-fourth-source')
    print('real Hindsight: deleted and restored scope fenced in-flight retain and rebuilt it')

    # Rotate B only after A's in-flight operation has been fenced. The same
    # session and sources must remain available under the new credential.
    rotated = b + '-rotated'
    register(db, {'app_id': b, 'config_revision': 1, 'tenants': ['studio'],
        'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'off'], 'max_jobs': 1},
        'credential': {'sha256': sha256(rotated.encode()).hexdigest(), 'principal': 'backend',
            'permissions': ['session.open', 'event.write', 'product.policy', 'memory.context',
                            'memory.search', 'owner.manage', 'memory.write_explicit'], 'tenants': ['studio']}})
    revoke(db, sha256(b.encode()).hexdigest())
    endpoint = BASE + '/sessions/' + sessions[b]['session_id'] + '/context'
    payload = {'purpose': 'direct_answer', 'query': b, 'budget': {'tokens': 512, 'encoding': 'o200k_base'}}
    denied = requests.post(endpoint, json=payload, headers={'Authorization': 'Bearer ' + b}, timeout=20)
    assert denied.status_code == 401, denied.text
    current = requests.post(endpoint, json=payload, headers={'Authorization': 'Bearer ' + rotated}, timeout=20)
    current.raise_for_status()
    assert b in current.json()['rendered'] and a not in current.json()['rendered'], current.text
    unbound = requests.post(endpoint, json=payload, headers={'Authorization': 'Bearer no-such-credential'}, timeout=20)
    assert unbound.status_code == 401, unbound.text
    print('real Hindsight: B credential rotation preserves authorized history and rejects old and unbound keys')
