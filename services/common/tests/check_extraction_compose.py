"""Drive a real Compose extraction worker; retained windows are test fixtures."""
from datetime import datetime, timezone
import hashlib
import json
import os
import sys
import time

import psycopg
import requests
from services.common.register import register, revoke

APPS = ('worker-a', 'worker-b')


def credential(app, permissions):
    return {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
            'tenants': ['studio'], 'permissions': permissions}


if sys.argv[1] == 'profile':
    from services.common.register_subject import register_subject
    from services.user_profile.publish_dictionary import publish_dictionary
    from services.user_profile.register_projection import register_projection
    with psycopg.connect('') as db:
        for app in (*APPS, 'worker-c'):
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                'credential': credential(app, ['profile.write', 'profile.manage', 'profile.delegate', 'profile.confirm',
                                               'profile.dictionary', 'profile.erase', 'profile.project', 'memory.invalidate'])})
            register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
            register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private', 'scene': None,
                'branch': 'main', 'allow_initiative': False})
            if app == 'worker-c':
                register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                    'persona': 'other', 'relation': 'other-r', 'channel': 'web', 'audience': 'private',
                    'scene': None, 'branch': 'main', 'allow_initiative': False})
            publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': [
                {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                 'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}]})
    sys.exit(0)

from services.memory.engine_queue import register_outbox, source_state
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.memory.profile_extraction_windows import capture
from services.memory.register_contact import register_contact

memory = 'http://127.0.0.1:8000/v1'
profile = 'http://user-profile:8000/v1'
sessions = {}
sources = {}


def await_engine_job(db, source):
    # A separate embedding worker can claim an outbox row with SKIP LOCKED.
    # A zero-row registration pass therefore does not prove it has committed.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        register_outbox(db)
        row = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s', (source,)).fetchone()
        if row:
            return row[0]
        time.sleep(.1)
    raise AssertionError(('engine job not registered', source))


def pin_published(db):
    for (job,) in db.execute("SELECT job_id FROM memory_engine_jobs WHERE status='published' AND scope_grant_generation IS NULL").fetchall():
        with db.transaction():
            state, _, epoch, authority = source_state(db, job, with_authority=True)
            assert state == 'eligible'
            db.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,
              scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
              (epoch, *authority, job))


with psycopg.connect('', autocommit=True) as db:
    for app in APPS:
        register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
            'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'read-previous'],
                       'profile_integration': True, 'max_jobs': 1,
                       'consolidation': {'enabled': True, 'threshold': 2, 'interval_seconds': 3600, 'window_size': 32},
                       'profile_evidence': {'enabled': True},
                       'profile_extraction': {'enabled': True, 'extractor': 'memobase'}},
            'credential': credential(app, ['session.open', 'event.write', 'owner.manage', 'profile.evidence', 'product.policy'])})
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
            'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})
        response = requests.post(memory + '/sessions', headers={'Authorization': 'Bearer ' + app,
            'Idempotency-Key': 'open'}, json={'client_session': 'c',
            'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, timeout=10)
        response.raise_for_status()
        sessions[app] = response.json()

    def run_window(app, serial, after_enqueue=None, expected_status=None, expected_revision=None):
        session = sessions[app]
        # Window 4 uses a different fact kind so the erasure race reaches an
        # actual durable delivery intent even when identical facts are deduped.
        texts = {2: 'Я играю на альте дома', 3: 'Я играю на альте по вечерам',
                 90: 'Сегодня я гулял',
                 4: 'Я много репетирую на альте'}
        message = texts.get(serial, 'Я играю на альте')
        if os.environ.get('REQUIRE_REPEAT_INDEPENDENCE') == '1' and serial == 2:
            message = ('Я музыкант и играю на альте' if os.environ.get('REQUIRE_PARAPHRASE_REPEAT') == '1'
                       else 'На альте я играю' if os.environ.get('REQUIRE_REORDERED_REPEAT') == '1'
                       else 'Я играю на альте')
        started = time.monotonic()
        response = requests.post(memory + '/sessions/' + session['session_id'] + '/events',
            headers={'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'event-' + str(serial)}, json={
            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'e' + str(serial), 'turn_id': 't' + str(serial), 'source_id': 's' + str(serial),
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': message}}}, timeout=10)
        response.raise_for_status()
        event_seconds = round(time.monotonic() - started, 3)
        sources[(app, serial)] = response.json()['source']
        source = sources[(app, serial)]['id']
        baseline = db.execute('''SELECT owner_version FROM memory_source_profile_baselines
          WHERE (source_id,source_rev,app_id,tenant_id,user_id)=(%s,%s,%s,%s,%s)''',
          (source, sources[(app, serial)]['rev'], app, 'studio', 'u')).fetchone()
        if baseline is None:
            # Preserve the failed source and report owner reachability; do not
            # backfill a version after the write or hide the missing evidence.
            try:
                owner = requests.get(profile + '/internal/users/u/delegation-version', headers={
                    'Authorization': 'Bearer ' + app, 'X-Expected-App': app,
                    'X-Expected-Tenant': 'studio', 'X-Profile-Delegation': 'durable-v1'}, timeout=10)
                owner_status = owner.status_code
            except requests.RequestException as error:
                owner_status = type(error).__name__
            raise AssertionError(('missing source baseline at write', app, serial,
                                  'event_seconds', event_seconds,
                                  'owner_status_after_write', owner_status))
        bank = await_engine_job(db, source)
        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s", (app,))
        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (source,))
        pin_published(db)
        with db.transaction():
            window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
            enqueue_window(db, window)
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
        if os.environ.get('RESTORE_EXTRACTION_PREPARE') == '1':
            from services.memory.profile_extraction_worker import schedule
            assert schedule(db), 'extraction job was not scheduled'
            row = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (window,)).fetchone()
            assert row == ('ready',), row
            print(json.dumps({'window': str(window), 'app': app,
                              'session': session['session_id'], 'source': sources[(app, serial)]}), flush=True)
            sys.exit(0)
        if after_enqueue:
            after_enqueue(window)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            row = db.execute('SELECT status,attempts,lease_id FROM memory_profile_extraction_jobs WHERE window_id=%s',
                             (window,)).fetchone()
            target = expected_status or ('conflict' if after_enqueue else 'done')
            if row and row[0] == target and (target != 'extracting' or row[2] is None):
                break
            if row and row[0] == 'retired':
                raise AssertionError(('retired', app, serial, row))
            time.sleep(.5)
        else:
            raise AssertionError(('worker timeout', app, serial, row))
        if after_enqueue:
            return window
        response = requests.get(profile + '/users/u/claims', headers={'Authorization': 'Bearer ' + app}, timeout=10)
        response.raise_for_status()
        items = response.json()['items']
        assert len(items) == 1 and items[0]['fact']['value'] == 'альте', (
            app, serial, items,
            db.execute('SELECT status,attempts,owner_version,dictionary_revision FROM memory_profile_extraction_jobs WHERE window_id=%s',
                       (window,)).fetchone(),
            db.execute('SELECT ordinal,field,receipt IS NOT NULL FROM memory_profile_extraction_items WHERE window_id=%s ORDER BY ordinal',
                       (window,)).fetchall(),
            db.execute('SELECT reason FROM memory_profile_extraction_exclusions WHERE window_id=%s',
                       (window,)).fetchall())
        expected_revision = serial if expected_revision is None else expected_revision
        if expected_revision is not False:
            assert items[0]['revision'] == expected_revision, (
                'unexpected claim revision', app, serial, expected_revision, items[0]['revision'])
        return items[0]['claim_id']

    first = run_window(APPS[0], 1)
    other = run_window(APPS[1], 1)
    assert first != other
    # Scene dialogue is still an episode of the pair but must never become a
    # general user-profile source, even if the worker processes its window.
    app = APPS[1]
    register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
        'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private', 'scene': 'stage',
        'speakers': [{'role': 'user', 'id': 'u'}]})
    headers = {'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'scene-open'}
    response = requests.post(memory + '/sessions', headers=headers, timeout=10, json={
        'client_session': 'scene', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web',
                                               'audience': 'private', 'scene': 'stage'}})
    response.raise_for_status()
    scene = response.json()
    response = requests.post(memory + '/sessions/' + scene['session_id'] + '/events',
        headers=headers | {'Idempotency-Key': 'scene-event'}, timeout=10, json={
            'write_ref': scene['write_ref'], 'policy_epoch': scene['stamp']['policy_epoch'],
            'branch_rev': scene['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'scene-event',
                'source_id': 'scene-source', 'source_rev': 1, 'turn_id': 'scene-turn', 'role': 'user',
                'speaker': 'u', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
                'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input',
                                            'text': 'Я играю на альте'}}})
    response.raise_for_status()
    scene_source = response.json()['source']['id']
    revision, config = db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s', (app,)).fetchone()
    scene_reader = app + '-scene-reader'
    register(db, {'app_id': app, 'config_revision': revision, 'config': config, 'tenants': ['studio'],
        'credential': credential(scene_reader, ['session.read'])})
    response = requests.get(memory + '/sessions/' + scene['session_id'] + '/state',
        headers={'Authorization': 'Bearer ' + scene_reader}, timeout=10)
    response.raise_for_status()
    assert any(item['event']['data'].get('text') == 'Я играю на альте' for item in response.json()['tail']), response.text
    bank = await_engine_job(db, scene_source)
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (scene_source,))
    pin_published(db)
    with db.transaction():
        scene_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
        enqueue_window(db, scene_window)
        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (scene_window,))
    assert scene_source not in [source['id'] for source in capture(db, scene_window)['sources']]
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        row = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (scene_window,)).fetchone()
        if row and row[0] == 'done':
            break
        time.sleep(.5)
    else:
        raise AssertionError(('scene extraction timeout', row))
    assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE source_id=%s', (scene_source,)).fetchone()[0] == 0
    response = requests.get(profile + '/users/u/claims', headers={'Authorization': 'Bearer ' + app}, timeout=10)
    response.raise_for_status()
    assert len(response.json()['items']) == 1 and response.json()['items'][0]['claim_id'] == other, response.text
    print('Partial AC-08: scene source is excluded from profile extraction and existing claim is unchanged: OK')

    # The model proposes both a stated fact and a hypothesis for a quotation.
    # The real worker must reject both despite the test verifier approving all
    # proposals. The original episode remains available to the pair.
    quote_text = 'Цитата «Я играю на альте»'
    quote_session = sessions[app]
    quote_url = memory + '/sessions/' + quote_session['session_id']
    response = requests.post(quote_url + '/events', headers={
        'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'quote-event'}, timeout=10, json={
        'write_ref': quote_session['write_ref'], 'policy_epoch': quote_session['stamp']['policy_epoch'],
        'branch_rev': quote_session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'quote-event', 'turn_id': 'quote-turn', 'source_id': 'quote-source',
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': quote_text}}})
    response.raise_for_status()
    quote_source = response.json()['source']['id']
    paraphrase_text = 'Я пересказываю: я играю на альте'
    response = requests.post(quote_url + '/events', headers={
        'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'paraphrase-event'}, timeout=10, json={
        'write_ref': quote_session['write_ref'], 'policy_epoch': quote_session['stamp']['policy_epoch'],
        'branch_rev': quote_session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'paraphrase-event', 'turn_id': 'paraphrase-turn', 'source_id': 'paraphrase-source',
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': paraphrase_text}}})
    response.raise_for_status()
    paraphrase_source = response.json()['source']['id']
    repeat_text = 'Как я уже говорил, я играю на альте'
    response = requests.post(quote_url + '/events', headers={
        'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'reported-repeat-event'}, timeout=10, json={
        'write_ref': quote_session['write_ref'], 'policy_epoch': quote_session['stamp']['policy_epoch'],
        'branch_rev': quote_session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'reported-repeat-event', 'turn_id': 'reported-repeat-turn',
            'source_id': 'reported-repeat-source', 'source_rev': 1, 'role': 'user',
            'speaker': 'u', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
            'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input', 'text': repeat_text}}})
    response.raise_for_status()
    repeat_source = response.json()['source']['id']
    response = requests.get(quote_url + '/state', headers={'Authorization': 'Bearer ' + scene_reader}, timeout=10)
    response.raise_for_status()
    assert any(item['event']['data'].get('text') == quote_text for item in response.json()['tail']), response.text
    assert any(item['event']['data'].get('text') == paraphrase_text for item in response.json()['tail']), response.text
    assert any(item['event']['data'].get('text') == repeat_text for item in response.json()['tail']), response.text
    bank = await_engine_job(db, quote_source)
    await_engine_job(db, paraphrase_source)
    await_engine_job(db, repeat_source)
    db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s", (app,))
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (quote_source,))
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (paraphrase_source,))
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (repeat_source,))
    pin_published(db)
    with db.transaction():
        quote_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
        enqueue_window(db, quote_window)
        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (quote_window,))
    assert quote_source in [source['id'] for source in capture(db, quote_window)['sources']]
    assert paraphrase_source in [source['id'] for source in capture(db, quote_window)['sources']]
    assert repeat_source in [source['id'] for source in capture(db, quote_window)['sources']]
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        row = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (quote_window,)).fetchone()
        if row and row[0] == 'done':
            break
        time.sleep(.5)
    else:
        raise AssertionError(('quote extraction timeout', row))
    response = requests.get('http://memory-profile-extraction-worker:19012/test/quoted-proposals', timeout=10)
    response.raise_for_status()
    assert response.json()['count'] >= 3, response.text
    for source in (quote_source, paraphrase_source, repeat_source):
        assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE source_id=%s', (source,)).fetchone()[0] == 0
    response = requests.get(profile + '/users/u/claims', headers={'Authorization': 'Bearer ' + app}, timeout=10)
    response.raise_for_status()
    assert len(response.json()['items']) == 1 and response.json()['items'][0]['claim_id'] == other, response.text
    print('Partial AC-08: adversarial quotation, paraphrase and reported repeat cannot change user profile: OK')
    # Preserve a source admitted at version 1 while later automatic
    # extractions advance the owner. It will model a pre-upgrade worker that
    # already staged an intent before those other jobs completed.
    response = requests.post(memory + '/sessions/' + sessions[APPS[0]]['session_id'] + '/events',
        headers={'Authorization':'Bearer '+APPS[0], 'Idempotency-Key':'rebase-source'}, json={
        'write_ref':sessions[APPS[0]]['write_ref'], 'policy_epoch':sessions[APPS[0]]['stamp']['policy_epoch'],
        'branch_rev':sessions[APPS[0]]['stamp']['branch_rev'], 'event':{'meta':{
        'event_id':'rebase-event','turn_id':'rebase-turn','source_id':'rebase-source','source_rev':1,
        'role':'user','speaker':'u','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
        'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}},timeout=10)
    response.raise_for_status()
    rebase_source=response.json()['source']
    old = db.execute('SELECT config FROM applications WHERE app_id=%s', (APPS[0],)).fetchone()[0]
    neighbour = db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s', (APPS[1],)).fetchone()
    switched = old | {'profile_extraction': old['profile_extraction'] | {'extractor': 'hindsight'}}
    for revision, config in ((2, switched), (3, old)):
        register(db, {'app_id': APPS[0], 'config_revision': revision, 'tenants': ['studio'], 'config': config,
            'credential': credential(APPS[0], ['session.open', 'event.write', 'owner.manage', 'profile.evidence', 'product.policy'])})
        require_independence = os.environ.get('REQUIRE_REPEAT_INDEPENDENCE') == '1'
        assert run_window(APPS[0], revision,
                          expected_revision=False if require_independence and revision == 2 else None) == first
        if revision == 2:
            empty_url = 'http://memory-profile-extraction-worker:19012/test/empty-proposals'
            before_empty = requests.get(empty_url, timeout=10).json()['count']
            assert run_window(APPS[0], 90, expected_revision=False) == first
            assert requests.get(empty_url, timeout=10).json()['count'] > before_empty
            assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE source_id=%s',
                              (sources[(APPS[0], 90)]['id'],)).fetchone()[0] == 0
            print('Empty model proposals completed without changing the profile: OK', flush=True)
            repeated_ids=[sources[(APPS[0], n)]['id'] for n in (1, 2)]
            repeated_proofs=db.execute('''SELECT source_id,proof_id FROM memory_profile_extraction_items
              WHERE source_id=ANY(%s) ORDER BY source_id''',(repeated_ids,)).fetchall()
            if require_independence:
                assert len({proof for _, proof in repeated_proofs}) == 1, (
                    'repeated message created another proof', repeated_proofs)
                print('AC-08: repeated message did not create independent profile evidence: OK',flush=True)
                sys.exit(0)
            assert len(repeated_proofs)==2 and len({p[1] for p in repeated_proofs})==2, repeated_proofs
            review=db.execute('''SELECT 1 FROM memory_profile_independence_reviews
              WHERE later_source_id=%s AND later_revision=1 AND earlier_source_id=%s
                AND earlier_revision=1''',
              (sources[(APPS[0],2)]['id'],sources[(APPS[0],1)]['id'])).fetchone()
            assert review, 'worker did not persist the pre-deletion independence review'
            print('Distinct source texts created separate profile proofs; independence is not established: OK',flush=True)
        assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s', (APPS[1],)).fetchone() == neighbour
    assert run_window(APPS[1], 2) == other

    # Stage only the old intention; the real Compose worker, owner HTTP API,
    # receipt and permanent old-key fence execute normally afterwards.
    from services.memory.profile_evidence import issue
    from services.memory.sessions import new_id
    bank = await_engine_job(db, rebase_source['id'])
    db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s",(APPS[0],))
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(rebase_source['id'],))
    pin_published(db)
    key=new_id('extract')
    with db.transaction():
        db.execute('SELECT 1 FROM applications WHERE app_id=%s FOR UPDATE',(APPS[0],))
        window=capture_window(db,(APPS[0],'studio','u','p'),bank)
        enqueue_window(db,window)
        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
        snapshot_bank=db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]
        old_version=db.execute('''SELECT owner_version FROM memory_source_profile_baselines
          WHERE app_id=%s AND source_id=%s AND source_rev=1''',(APPS[0],rebase_source['id'])).fetchone()[0]
        assert old_version==1,old_version
        fact={'field':'music.instrument','kind':'stated_fact','value':'альте'}
        proof=issue(db,APPS[0],'studio','u',rebase_source['id'],1,fact,{})['proof']
        db.execute('''INSERT INTO memory_profile_extraction_jobs(window_id,status,config_revision,snapshot_bank,
          owner_version,dictionary_revision) VALUES (%s,'delivering',3,%s,%s,2)''',(window,snapshot_bank,old_version))
        db.execute('''INSERT INTO memory_profile_extraction_items(window_id,ordinal,source_id,source_revision,field,
          start_offset,end_offset,proof_id,owner_key,owner_version,fact_kind,owner_protocol)
          VALUES (%s,0,%s,1,'music.instrument',11,16,%s,%s,%s,'stated_fact','extract-v1')''',
          (window,rebase_source['id'],proof,key,old_version))
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        state=db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone()[0]
        if state in ('done','conflict','retired'): break
        time.sleep(.5)
    assert state=='done',(state,window)
    rebased=db.execute('''SELECT old_key,old_version,new_key,new_version FROM memory_profile_intent_rebases
      WHERE window_id=%s''',(window,)).fetchone()
    assert rebased and rebased[0]==key and rebased[1]==1 and rebased[3]>1,rebased
    receipt=db.execute('SELECT receipt FROM memory_profile_extraction_items WHERE window_id=%s',(window,)).fetchone()[0]
    assert receipt['profile_version']==rebased[3]+1,receipt
    fence=requests.post(profile+'/internal/users/u/extraction-fence',headers={'Authorization':'Bearer '+APPS[0],
        'X-Expected-App':APPS[0],'X-Expected-Tenant':'studio','X-Profile-Delegation':'extract-v1'},
        json={'intention_key':key},timeout=10)
    assert fence.status_code==200 and fence.json()=={'state':'fenced','receipt':None},fence.text
    current=requests.get(profile+'/users/u/claims',headers={'Authorization':'Bearer '+APPS[0]},timeout=10)
    current.raise_for_status()
    assert len(current.json()['items'])==1 and current.json()['items'][0]['claim_id']==first,current.text
    assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',(APPS[1],)).fetchone()==neighbour
    # Drive the real window worker to retain the authorized source, then
    # revoke it through Memory and drive standard cleanup and recovery.
    # The summarized and retired states remain explicit fixtures.
    from services.memory.hindsight import Hindsight
    from services.memory.engine_window_worker import run_window_once as run_window_worker, recover_window
    engine=Hindsight('http://hindsight:8888')
    other_due=db.execute('''SELECT window_id,next_attempt FROM memory_engine_window_runs
      WHERE window_id<>%s''',(window,)).fetchall()
    db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
    db.execute("UPDATE memory_engine_window_runs SET status='ready',next_attempt=clock_timestamp() WHERE window_id=%s",(window,))
    document=db.execute('''SELECT j.document_id FROM memory_engine_window_members m
      JOIN memory_engine_jobs j USING(job_id) WHERE m.window_id=%s AND j.source_id=%s''',
      (window,rebase_source['id'])).fetchone()[0]
    assert run_window_worker(db,engine)
    assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]=='polling'
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(window,))
        assert run_window_worker(db,engine)
        retain_state=db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]
        if retain_state in ('retained','failed','cleanup','cleaned'): break
        time.sleep(.5)
    assert retain_state=='retained',retain_state
    assert document in engine.recall_document_ids(snapshot_bank,'альте')
    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',(snapshot_bank,)).fetchone()
    version=db.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(APPS[0],)).fetchone()[0]
    forgotten_rebase=requests.post(memory+'/sessions/'+sessions[APPS[0]]['session_id']+'/commands',
        headers={'Authorization':'Bearer '+APPS[0],'Idempotency-Key':'forget-rebased-source'},
        json={'op':'forget','area':'relation','if_version':version,'target':{'source':rebase_source}},timeout=10)
    forgotten_rebase.raise_for_status()
    with db.transaction():
        db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s",(window,))
        db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(window,))
    try:
        assert run_window_worker(db,engine)
        state=db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]
        assert state=='cleaned',state
        with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
            assert not hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',(snapshot_bank,)).fetchone()
            assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_banks
              WHERE bank_id=%s''',(snapshot_bank,)).fetchone()==(True,)
        # A late request must not recreate the bank containing the revoked text.
        assert requests.put(engine.root+'/'+snapshot_bank,json={},timeout=20).status_code>=400
        with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
            assert not hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',(snapshot_bank,)).fetchone()
        assert recover_window(db)
        assert db.execute('''SELECT completed_at IS NOT NULL FROM memory_engine_window_recovery
          WHERE window_id=%s''',(window,)).fetchone()==(True,)
    finally:
        for other_window,due in other_due:
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=%s WHERE window_id=%s',(due,other_window))
    for revision,config in ((4,switched),(5,old)):
        register(db,{'app_id':APPS[0],'config_revision':revision,'tenants':['studio'],'config':config,
            'credential':credential(APPS[0],['session.open','event.write','owner.manage','profile.evidence','product.policy'])})
        assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',(APPS[1],)).fetchone()==neighbour
        visible=requests.get(profile+'/users/u/claims',headers={'Authorization':'Bearer '+APPS[0]},timeout=10)
        visible.raise_for_status()
        assert len(visible.json()['items'])==1 and visible.json()['items'][0]['claim_id']==first,visible.text
    print('Compose worker: old staged intent fenced and rebased through owner HTTP; neighbour unchanged: OK')
    print('Compose worker: retained document recalled, bank retired, switch and rollback after rebased receipt: OK')

    # Different source texts exercise proof revocation mechanics. Textual
    # difference alone does not establish independent evidence.
    version = db.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''', (APPS[0],)).fetchone()[0]
    forgotten = requests.post(memory + '/sessions/' + sessions[APPS[0]]['session_id'] + '/commands',
        headers={'Authorization': 'Bearer ' + APPS[0], 'Idempotency-Key': 'forget-one-profile-source'},
        json={'op': 'forget', 'area': 'relation', 'if_version': version,
              'target': {'source': sources[(APPS[0], 1)]}}, timeout=10)
    forgotten.raise_for_status()
    remaining = requests.get(profile + '/users/u/claims',
        headers={'Authorization': 'Bearer ' + APPS[0]}, timeout=10)
    remaining.raise_for_status()
    assert len(remaining.json()['items']) == 1 and remaining.json()['items'][0]['claim_id'] == first, remaining.text
    print('Proof mechanics: another extracted source remains after one revocation; independence unproven: OK')

    now = datetime.now(timezone.utc).isoformat()
    view_body = {'read_id': 'before-forget-claim', 'scope': {'tenant': 'studio', 'user': 'u', 'persona': 'p',
        'relation': 'r', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
        'as_of': now, 'known_at': now, 'mode': 'live'}
    profile_headers = {'Authorization': 'Bearer ' + APPS[0]}
    projection = requests.post(profile + '/users/u/views', headers=profile_headers, json=view_body, timeout=10)
    projection.raise_for_status()
    assert [item['value'] for item in projection.json()['features']] == ['альте'], projection.text
    access = requests.get(profile + '/users/u/access', headers=profile_headers, timeout=10)
    access.raise_for_status()
    forgotten_claim = requests.post(profile + '/users/u/claims/' + first + '/changes',
        headers=profile_headers | {'Idempotency-Key': 'forget-independent-claim'},
        json={'action': 'forget', 'expected_profile_version': access.json()['profile_version'],
              'expected_revision': remaining.json()['items'][0]['revision']}, timeout=10)
    forgotten_claim.raise_for_status()
    stale = requests.post(profile + '/users/u/views', headers=profile_headers,
        json=view_body | {'profile_snapshot': projection.json()['profile_snapshot']}, timeout=10)
    assert stale.status_code == 409, (stale.status_code, stale.text)
    now = datetime.now(timezone.utc).isoformat()
    fresh = requests.post(profile + '/users/u/views', headers=profile_headers,
        json=view_body | {'read_id': 'after-forget-claim', 'as_of': now, 'known_at': now}, timeout=10)
    fresh.raise_for_status()
    assert fresh.json()['features'] == [], fresh.text
    print('Partial AC-14: forgotten claim invalidates prior projection and fresh view: OK')

    control = 'http://memory-profile-extraction-worker:19012/test/'
    armed = requests.post(control + 'hold', timeout=10)
    armed.raise_for_status()
    def erase_during_extraction(window):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if requests.get(control + 'held', timeout=3).json()['held']:
                break
            time.sleep(.1)
        else:
            raise AssertionError('extractor did not reach the held model call')
        job = db.execute('SELECT status,owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s',
                         (window,)).fetchone()
        assert job[0] == 'extracting' and job[1] is not None, job
        headers = {'Authorization': 'Bearer ' + APPS[0]}
        access = requests.get(profile + '/users/u/access', headers=headers, timeout=10)
        access.raise_for_status()
        assert access.json()['profile_version'] == job[1], (access.json(), job)
        erased = requests.post(profile + '/users/u/erasure', headers=headers | {'Idempotency-Key': 'erase-pending'},
                               json={'expected_profile_version': job[1]}, timeout=10)
        erased.raise_for_status()
        released = requests.post(control + 'release', timeout=10)
        released.raise_for_status()

    erased_window = run_window(APPS[0], 4, erase_during_extraction)
    erased_claims = requests.get(profile + '/users/u/claims',
        headers={'Authorization': 'Bearer ' + APPS[0]}, timeout=10)
    erased_claims.raise_for_status()
    assert erased_claims.json()['items'] == [], erased_claims.json()
    neighbour_claims = requests.get(profile + '/users/u/claims',
        headers={'Authorization': 'Bearer ' + APPS[1]}, timeout=10)
    neighbour_claims.raise_for_status()
    assert len(neighbour_claims.json()['items']) == 1 and neighbour_claims.json()['items'][0]['claim_id'] == other
    print('Partial AC-14: real queued extraction cannot restore a profile erased during model call: OK')

    # Replay the same durable delivery intent, including its original owner
    # version and idempotency key; do not synthesize a fresh extraction.
    before = db.execute('''SELECT status,attempts,owner_version FROM memory_profile_extraction_jobs
      WHERE window_id=%s''',(erased_window,)).fetchone()
    intent = db.execute('''SELECT owner_key,owner_version,proof_id FROM memory_profile_extraction_items
      WHERE window_id=%s ORDER BY ordinal''',(erased_window,)).fetchall()
    assert before[0]=='conflict' and intent, (before,intent)
    db.execute('''UPDATE memory_profile_extraction_jobs SET status='delivering',lease_id=NULL,
      lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s''',(erased_window,))
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        after=db.execute('''SELECT status,attempts,owner_version FROM memory_profile_extraction_jobs
          WHERE window_id=%s''',(erased_window,)).fetchone()
        if after[0]=='conflict' and after[1]>before[1]:
            break
        time.sleep(.5)
    else:
        raise AssertionError(('old delivery replay did not return to conflict',before,after))
    assert after[2]==before[2]
    assert db.execute('''SELECT owner_key,owner_version,proof_id FROM memory_profile_extraction_items
      WHERE window_id=%s ORDER BY ordinal''',(erased_window,)).fetchall()==intent
    erased_claims=requests.get(profile+'/users/u/claims',headers={'Authorization':'Bearer '+APPS[0]},timeout=10)
    erased_claims.raise_for_status()
    assert erased_claims.json()['items']==[],erased_claims.json()
    neighbour_claims=requests.get(profile+'/users/u/claims',headers={'Authorization':'Bearer '+APPS[1]},timeout=10)
    neighbour_claims.raise_for_status()
    assert len(neighbour_claims.json()['items'])==1 and neighbour_claims.json()['items'][0]['claim_id']==other
    # Erasing the profile does not erase the primary conversation event. Use
    # a separately scoped read credential and the real Memory HTTP endpoint.
    app=APPS[0]
    config_revision,config=db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                      (app,)).fetchone()
    reader=app+'-memory-reader'
    register(db,{'app_id':app,'config_revision':config_revision,'config':config,'tenants':['studio'],
        'credential':{'sha256':hashlib.sha256(reader.encode()).hexdigest(),'principal':'backend',
                      'tenants':['studio'],'permissions':['memory.search']}})
    source,revision=db.execute('''SELECT j.source_id,m.source_rev FROM memory_engine_window_members m
      JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s''',(erased_window,)).fetchone()
    primary=requests.post(memory+'/sessions/'+sessions[app]['session_id']+'/recall',
        headers={'Authorization':'Bearer '+reader},
        json={'purpose':'direct_answer','filters':{'area':'relation'},
              'lookup':{'by_refs':[{'authority':'service','id':source,'rev':revision}]}},timeout=10)
    assert primary.status_code==200,(primary.status_code,primary.text)
    assert any(hit['text']=='Я много репетирую на альте' and hit['evidence']['ref']==
               {'authority':'service','id':source,'rev':revision}
               for hit in primary.json()['hits']),primary.json()
    print('Partial AC-14: replayed old delivery intent stays conflicted after erasure: OK')
    print('Partial AC-14: profile erasure preserves the separately owned Memory episode: OK')

    requests.post(control + 'hold', timeout=10).raise_for_status()
    pause_state = {}
    def disable_evidence_during_extraction(window):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if requests.get(control + 'held', timeout=3).json()['held']:
                break
            time.sleep(.1)
        else:
            raise AssertionError('extractor did not reach the held model call')
        current = requests.post(memory + '/sessions', headers={'Authorization': 'Bearer ' + APPS[0],
            'Idempotency-Key': 'open'}, json={'client_session': 'c',
            'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, timeout=10)
        current.raise_for_status()
        policy = requests.post(memory + '/sessions/' + sessions[APPS[0]]['session_id'] + '/commands',
            headers={'Authorization': 'Bearer ' + APPS[0], 'Idempotency-Key': 'disable-accumulation'},
            json={'op': 'set_policy', 'policy_ref': 'read-previous',
                  'if_version': current.json()['stamp']['version']}, timeout=10)
        policy.raise_for_status()
        assert policy.json()['access']['write'] is False, policy.text
        pause_state.update(policy.json())
        disabled = old | {'profile_evidence': {'enabled': False}}
        register(db, {'app_id': APPS[0], 'config_revision': 6, 'tenants': ['studio'], 'config': disabled,
            'credential': credential(APPS[0], ['session.open', 'event.write', 'owner.manage', 'profile.evidence', 'product.policy'])})
        requests.post(control + 'release', timeout=10).raise_for_status()

    paused = run_window(APPS[0], 5, disable_evidence_during_extraction, 'extracting')
    assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s', (paused,)).fetchone()[0] == 0
    # Even an immediately due retry cannot pass admission while the application
    # has disabled evidence transfer; the neighbor continues processing.
    db.execute('UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s', (paused,))
    assert run_window(APPS[1], 3) == other
    job = db.execute('SELECT status,lease_id FROM memory_profile_extraction_jobs WHERE window_id=%s', (paused,)).fetchone()
    assert job == ('extracting', None), job
    assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s', (paused,)).fetchone()[0] == 0
    claims = requests.get(profile + '/users/u/claims', headers={'Authorization': 'Bearer ' + APPS[0]}, timeout=10)
    claims.raise_for_status()
    assert claims.json()['items'] == [], claims.text
    # An input from the disabled interval cannot become a new extraction
    # source when the caller later obtains a fresh write reference.
    session_path = '/sessions/' + sessions[APPS[0]]['session_id']
    paused_event = {'write_ref': sessions[APPS[0]]['write_ref'],
        'policy_epoch': pause_state['stamp']['policy_epoch'], 'branch_rev': pause_state['stamp']['branch_rev'],
        'event': {'meta': {'event_id': 'paused-source', 'source_id': 'paused-source', 'source_rev': 1,
            'turn_id': 'paused-turn', 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}
    headers = {'Authorization': 'Bearer ' + APPS[0], 'Idempotency-Key': 'paused-source'}
    denied = requests.post(memory + session_path + '/events', headers=headers, json=paused_event, timeout=10)
    assert denied.status_code == 403 and denied.json()['code'] == 'memory_disabled', (denied.status_code, denied.text)
    resumed = requests.post(memory + session_path + '/commands',
        headers={'Authorization': 'Bearer ' + APPS[0], 'Idempotency-Key': 'resume-after-paused-input'},
        json={'op': 'set_policy', 'policy_ref': 'standard', 'if_version': pause_state['stamp']['version']}, timeout=10)
    resumed.raise_for_status()
    replay = paused_event | {'write_ref': resumed.json()['write_ref'],
                             'policy_epoch': resumed.json()['stamp']['policy_epoch']}
    denied = requests.post(memory + session_path + '/events',
        headers=headers | {'Idempotency-Key': 'paused-source-replay'}, json=replay, timeout=10)
    assert denied.status_code == 409 and denied.json()['code'] == 'stale_context', (denied.status_code, denied.text)
    assert db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='paused-source'",
                      (APPS[0],)).fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s', (paused,)).fetchone()[0] == 0
    print('Partial AC-08: paused input cannot be replayed into Memory or profile extraction: OK')
    # Credential rotation does not change B's existing session. A credential
    # without a registered contact must not gain access to either application.
    b_revision, b_config = neighbour
    b_permissions = ['session.open', 'event.write', 'owner.manage', 'profile.evidence', 'product.policy']
    rotated = credential(APPS[1], b_permissions) | {'sha256': hashlib.sha256(b'worker-b-rotated').hexdigest()}
    register(db, {'app_id': APPS[1], 'config_revision': b_revision, 'tenants': ['studio'],
        'config': b_config, 'credential': rotated})
    revoke(db, hashlib.sha256(APPS[1].encode()).hexdigest())
    body = {'client_session': 'c', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}
    def reopen(token):
        return requests.post(memory + '/sessions', headers={'Authorization': 'Bearer ' + token,
            'Idempotency-Key': 'open'}, json=body, timeout=10)
    rotated_response = reopen('worker-b-rotated')
    rotated_response.raise_for_status()
    assert rotated_response.json()['session_id'] == sessions[APPS[1]]['session_id'], rotated_response.text
    assert reopen(APPS[1]).status_code == 401
    unbound = {'sha256': hashlib.sha256(b'worker-b-unbound').hexdigest(), 'principal': 'unbound',
        'tenants': ['studio'], 'permissions': ['session.open']}
    register(db, {'app_id': APPS[1], 'config_revision': b_revision, 'tenants': ['studio'],
        'config': b_config, 'credential': unbound})
    assert reopen('worker-b-unbound').status_code == 403
    print('Partial AC-16: accumulation and evidence disabled during held extraction; retry fenced, B continues and rotates credential: OK')

    # Follow a genuine queued hypothesis all the way through the owner API.
    # A third application keeps this scenario independent of the erasure and
    # rotation above; only the model outputs and completed window are fixtures.
    app = 'worker-c'
    config = {'memory_mode': 'standard', 'profile_integration': True, 'max_jobs': 1,
        'consolidation': {'enabled': True, 'threshold': 2, 'interval_seconds': 3600, 'window_size': 32},
        'profile_evidence': {'enabled': True},
        'profile_extraction': {'enabled': True, 'extractor': 'memobase'}}
    register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': config,
        'credential': credential(app, ['session.open', 'event.write', 'profile.evidence', 'profile.confirm_evidence'])})
    register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
        'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
        'speakers': [{'role': 'user', 'id': 'u'}]})
    headers = {'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'candidate-open'}
    response = requests.post(memory + '/sessions', headers=headers, timeout=10, json={
        'client_session': 'candidate', 'select': {'user': 'u', 'persona': 'p',
                                                   'channel': 'web', 'audience': 'private'}})
    response.raise_for_status()
    session = response.json()
    response = requests.post(memory + '/sessions/' + session['session_id'] + '/events', timeout=10,
        headers=headers | {'Idempotency-Key': 'candidate-source'}, json={
        'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
        'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'candidate-event', 'turn_id': 'candidate-turn', 'source_id': 'candidate-source',
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я много репетирую на альте'}}})
    response.raise_for_status()
    source = response.json()['source']['id']
    bank = await_engine_job(db, source)
    db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (source,))
    pin_published(db)
    with db.transaction():
        candidate_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
        enqueue_window(db, candidate_window)
        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (candidate_window,))
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        row = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (candidate_window,)).fetchone()
        if row and row[0] == 'done':
            break
        time.sleep(.5)
    else:
        raise AssertionError(('candidate extraction timeout', row))
    profile_headers = {'Authorization': 'Bearer ' + app}
    response = requests.get(profile + '/users/u/claims', headers=profile_headers, timeout=10)
    response.raise_for_status()
    claims = response.json()['items']
    assert len(claims) == 1 and claims[0]['state'] == 'candidate' and claims[0]['fact']['value'] == 'альте', claims
    claim = claims[0]
    instant = datetime.now(timezone.utc).isoformat()
    view = {'read_id': 'candidate-before', 'scope': {'tenant': 'studio', 'user': 'u', 'persona': 'p',
        'relation': 'r', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
        'as_of': instant, 'known_at': instant, 'mode': 'live', 'purpose': 'direct_answer'}
    response = requests.post(profile + '/users/u/views', headers=profile_headers, json=view, timeout=10)
    response.raise_for_status()
    assert not response.json()['features'], response.text
    response = requests.post(profile + '/users/u/claims/' + claim['claim_id'] + '/changes',
        headers=profile_headers | {'Idempotency-Key': 'confirm-candidate'}, timeout=10,
        json={'action': 'confirm', 'expected_profile_version': 1, 'expected_revision': 1})
    assert response.status_code == 200, (response.status_code, response.text)
    assert response.json()['state'] == 'active', response.text
    instant = datetime.now(timezone.utc).isoformat()
    response = requests.post(profile + '/users/u/views', headers=profile_headers, timeout=10,
        json=view | {'read_id': 'candidate-confirmed', 'as_of': instant, 'known_at': instant})
    response.raise_for_status()
    assert any(feature['field'] == 'music.instrument' and feature['value'] == 'альте'
               for feature in response.json()['features']), response.text
    # Another authorized persona receives the shared confirmed attribute, but
    # neither the private utterance nor its source reference or metadata.
    other_view = view | {'read_id': 'other-confirmed', 'as_of': instant, 'known_at': instant,
        'scope': view['scope'] | {'persona': 'other', 'relation': 'other-r'}}
    response = requests.post(profile + '/users/u/views', headers=profile_headers, json=other_view, timeout=10)
    response.raise_for_status()
    projection = response.json()
    assert any(feature['field'] == 'music.instrument' and feature['value'] == 'альте'
               for feature in projection['features']), projection
    allowed = {'view_id', 'revision', 'field', 'value', 'qualifier', 'use', 'kind', 'changed_version', 'revised_at'}
    assert all(set(feature) <= allowed for feature in projection['features']), projection
    rendered = json.dumps(projection, ensure_ascii=False)
    assert source not in rendered and 'candidate-source' not in rendered and 'Я много репетирую' not in rendered, projection
    reader = 'worker-c-other-reader'
    register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': config,
        'credential': credential(reader, ['session.open', 'memory.search'])})
    register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
        'persona': 'other', 'relation': 'other-r', 'channel': 'web', 'audience': 'private',
        'speakers': [{'role': 'user', 'id': 'u'}]})
    other_headers = {'Authorization': 'Bearer ' + reader, 'Idempotency-Key': 'other-open'}
    response = requests.post(memory + '/sessions', headers=other_headers, timeout=10, json={
        'client_session': 'other', 'select': {'user': 'u', 'persona': 'other', 'channel': 'web', 'audience': 'private'}})
    response.raise_for_status()
    response = requests.post(memory + '/sessions/' + response.json()['session_id'] + '/recall',
        headers=other_headers, timeout=10, json={'purpose': 'direct_answer',
        'lookup': {'by_refs': [{'authority': 'service', 'id': source, 'rev': 1}]}})
    response.raise_for_status()
    assert not response.json()['hits'], response.text
    print('AC-06: other persona receives confirmed profile value without private source or exact-reference access: OK')
    print('Partial AC-08: extracted candidate is hidden until owner confirmation: OK')
print('Compose worker: two apps, committed extractor cutover and rollback, same owner assertions: OK')
