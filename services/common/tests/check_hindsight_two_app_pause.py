"""Hold real Hindsight retains while one of two applications disables writes."""
from datetime import datetime, timezone
from hashlib import sha256
import os
import time

import psycopg
import requests

from services.common.register import register, revoke
from services.memory.engine_queue import register_outbox
from services.memory.engine_queue import source_state
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight
from services.memory.register_contact import register_contact
from services.memory.register_profile_notifier import register_notifier
from services.common.register_subject import register_subject

apps = ('pause-a', 'pause-b')
base = 'http://127.0.0.1:8000/v1'
control = 'http://hindsight:19999/__control/'
engine = Hindsight('http://hindsight:8888')
permissions = ['session.open', 'event.write', 'memory.context', 'memory.write_explicit', 'owner.manage', 'product.policy']
settings = {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'read-previous'],
            'profile_integration': True, 'profile_evidence': {'enabled': True}, 'max_jobs': 2,
            'profile_extraction': {'enabled': True, 'extractor': 'hindsight'}}
neighbor_settings = settings | {'profile_integration': False}


def post(app, path, body, key):
    response = requests.post(base + path, json=body, timeout=30,
        headers={'Authorization': 'Bearer ' + app, 'Idempotency-Key': key})
    response.raise_for_status()
    return response.json()


def registration(app, revision, config):
    return {'app_id': app, 'config_revision': revision, 'tenants': ['studio'], 'config': config,
        'credential': {'sha256': sha256(app.encode()).hexdigest(), 'principal': 'backend',
                       'permissions': permissions, 'tenants': ['studio']}}


def await_engine_job(db, app, source):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        register_outbox(db)
        row = db.execute('''SELECT job_id,bank_id,document_id,operation_id
          FROM memory_engine_jobs WHERE app_id=%s AND source_id=%s''', (app, source)).fetchone()
        if row:
            return row
        time.sleep(.1)
    raise AssertionError(('engine job not registered', app, source))


with psycopg.connect('', autocommit=True) as db:
    sessions, jobs, banks, documents, operations = {}, {}, {}, {}, {}
    for app in apps:
        register(db, registration(app, 1, settings if app == apps[0] else neighbor_settings))
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
            'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})
        sessions[app] = post(app, '/sessions', {'client_session': 'same-chat', 'select': {
            'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
        path = '/sessions/' + sessions[app]['session_id']
        fact = post(app, path + '/commands', {'op': 'remember', 'area': 'relation',
            'write_ref': sessions[app]['write_ref'], 'fact': {'field': 'instrument', 'kind': 'stated_fact',
            'value': 'viola-' + app}, 'basis': {'inline': {'id': 'same-source', 'rev': 1, 'speaker': 'u',
            'origin': 'form', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text',
            'text': 'instrument viola-' + app}}}, 'same-write')
        jobs[app], banks[app], documents[app], operations[app] = await_engine_job(db, app, fact['source']['id'])
        engine._request('PUT', '/' + banks[app], {})
        engine._request('PATCH', '/' + banks[app] + '/config', {'updates': {
            'retain_extraction_mode': 'chunks', 'enable_auto_consolidation': False}})
    assert banks[apps[0]] != banks[apps[1]]
    notifier = {'sha256': sha256(b'pause-a-notifier').hexdigest(), 'principal': 'profile',
                'permissions': ['profile.invalidate'], 'tenants': ['studio']}
    register(db, registration(apps[0], 1, settings) | {'credential': notifier})
    register_notifier(db, {'app_id': apps[0], 'tenant': 'studio', 'principal': 'profile', 'user': 'u'})
    with psycopg.connect('postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile',
                         autocommit=True) as profile_db:
        profile_credential = {'sha256': sha256(b'pause-a').hexdigest(), 'principal': 'backend',
                              'permissions': ['profile.write', 'profile.erase', 'profile.delegate', 'profile.dictionary'], 'tenants': ['studio']}
        register(profile_db, {'app_id': apps[0], 'config_revision': 1, 'tenants': ['studio'],
                              'config': {}, 'credential': profile_credential})
        register_subject(profile_db, {'app_id': apps[0], 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
        from services.user_profile.publish_dictionary import publish_dictionary
        publish_dictionary(profile_db, {'app_id': apps[0], 'expected_revision': 1, 'fields': [
            {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
             'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True},
            {'field': 'human.interest', 'value_type': 'string', 'allowed_values': [],
             'purpose': 'preference', 'action_axis': None, 'accept_hypothesis': True}]})
        response = requests.post('http://user-profile:8000/v1/users/u/claims', timeout=10,
            headers={'Authorization': 'Bearer pause-a', 'Idempotency-Key': 'profile-before'},
            json={'expected_profile_version': 0, 'input': {'fact': {'field': 'human.interest',
                  'kind': 'stated_preference', 'value': 'music'}, 'basis': {'type': 'setting', 'form_id': 'form'}}})
        response.raise_for_status()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            notice = profile_db.execute("SELECT event_id,delivered_at,attempts FROM user_profile_outbox WHERE app_id=%s AND profile_version=1", (apps[0],)).fetchone()
            if notice and notice[1] and notice[2] >= 1:
                break
            time.sleep(.2)
        else:
            raise AssertionError('initial profile notice not delivered')
    # A previously retained conversational source provides a window for a
    # separate extraction while the two newer real retains are in flight.
    session = sessions[apps[0]]
    event = post(apps[0], '/sessions/' + session['session_id'] + '/events', {
        'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
        'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {
            'event_id': 'profile-event', 'turn_id': 'profile-turn', 'source_id': 'profile-source',
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, 'profile-event')
    profile_job, profile_bank, _, _ = await_engine_job(db, apps[0], event['source']['id'])
    reflect = os.environ.get('PROFILE_REFLECT_TEST_URL', 'http://127.0.0.1:19012/test/')
    requests.post(reflect + 'hold', timeout=10).raise_for_status()
    # This earlier publication and its summarized window are fixtures; the
    # two retains below are the real engine operations under test.
    with db.transaction():
        state, _, epoch, authority = source_state(db, profile_job, with_authority=True)
        assert state == 'eligible'
        db.execute('''UPDATE memory_engine_jobs SET status='published',policy_epoch=%s,
          scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''', (epoch, *authority, profile_job))
        window = capture_window(db, (apps[0], 'studio', 'u', 'p'), profile_bank)
        assert window
        enqueue_window(db, window)
        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>ALL(%s)",
               (list(jobs.values()),))
    requests.post(control + 'hold', timeout=10).raise_for_status()
    try:
        # Both jobs are admitted while A's first embedding request is held.
        for _ in range(2):
            assert run_once(db, engine)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            states = [engine.operation(banks[a], operations[a]) for a in apps]
            if requests.get(control + 'status', timeout=10).json()['started'] and all(
                    state in ('pending', 'processing') for state in states):
                break
            assert not any(state in ('failed', 'cancelled', 'completed') for state in states), states
            time.sleep(.2)
        else:
            raise AssertionError(('both retains did not enter the engine', states))
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if requests.get(reflect + 'held', timeout=3).json()['held']:
                break
            time.sleep(.1)
        else:
            raise AssertionError(('profile extraction did not reach model', db.execute(
                'SELECT status,attempts FROM memory_profile_extraction_jobs WHERE window_id=%s', (window,)).fetchone()))
        app = apps[0]
        path = '/sessions/' + sessions[app]['session_id']
        current = post(app, '/sessions', {'client_session': 'same-chat', 'select': {
            'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
        policy = post(app, path + '/commands', {'op': 'set_policy', 'policy_ref': 'read-previous',
            'if_version': current['stamp']['version']}, 'pause')
        assert policy['access']['write'] is False
        register(db, registration(app, 2, settings | {'profile_evidence': {'enabled': False}}))
        assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s', (apps[1],)).fetchone() == (1, neighbor_settings)
        # Rotate B while both engine operations are still held, not after the
        # isolation race has already finished.
        rotated = apps[1] + '-rotated'
        rotated_credential = registration(apps[1], 1, neighbor_settings)['credential'] | {
            'sha256': sha256(rotated.encode()).hexdigest()}
        register(db, registration(apps[1], 1, neighbor_settings) | {'credential': rotated_credential})
        revoke(db, sha256(apps[1].encode()).hexdigest())
        reopened = post(rotated, '/sessions', {'client_session': 'same-chat', 'select': {
            'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
        assert reopened['session_id'] == sessions[apps[1]]['session_id']
        unbound = {'sha256': sha256(b'pause-b-unbound').hexdigest(), 'principal': 'unbound',
                   'permissions': ['session.open'], 'tenants': ['studio']}
        register(db, registration(apps[1], 1, neighbor_settings) | {'credential': unbound})
        denied = requests.post(base + '/sessions', json={'client_session': 'same-chat', 'select': {
            'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, timeout=10,
            headers={'Authorization': 'Bearer pause-b-unbound', 'Idempotency-Key': 'open'})
        assert denied.status_code == 403, denied.text
        with psycopg.connect('postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile',
                             autocommit=True) as profile_db:
            erased = requests.post('http://user-profile:8000/v1/users/u/erasure', timeout=10,
                headers={'Authorization': 'Bearer pause-a', 'Idempotency-Key': 'erase-during-retain'},
                json={'expected_profile_version': 1})
            erased.raise_for_status()
            assert erased.json()['state'] == 'erased' and erased.json()['profile_version'] == 2, erased.text
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                notice = profile_db.execute("SELECT event_id,delivered_at,attempts FROM user_profile_outbox WHERE app_id=%s AND profile_version=2", (app,)).fetchone()
                if notice and notice[1] and notice[2] >= 1:
                    break
                time.sleep(.2)
            else:
                raise AssertionError('erasure notice not delivered during retain')
            subject_version = db.execute("SELECT version FROM memory_subject_versions WHERE app_id=%s AND tenant_id='studio' AND user_id='u'", (app,)).fetchone()
            profile_db.execute("UPDATE user_profile_outbox SET delivered_at=NULL,next_attempt=clock_timestamp() WHERE event_id=%s", (notice[0],))
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                replay = profile_db.execute('SELECT delivered_at,attempts FROM user_profile_outbox WHERE event_id=%s', (notice[0],)).fetchone()
                if replay and replay[0] and replay[1] >= 2:
                    break
                time.sleep(.2)
            else:
                raise AssertionError('profile notice replay not delivered during retain')
        assert db.execute('SELECT count(*) FROM memory_profile_notice_events WHERE app_id=%s AND event_id=%s',
                          (app, notice[0])).fetchone() == (1,)
        assert db.execute("SELECT version FROM memory_subject_versions WHERE app_id=%s AND tenant_id='studio' AND user_id='u'", (app,)).fetchone() == subject_version
        assert all(engine.operation(banks[a], operations[a]) in ('pending', 'processing') for a in apps)
        requests.post(reflect + 'release', timeout=10).raise_for_status()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            extraction = db.execute('SELECT status,attempts,lease_id FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                    (window,)).fetchone()
            if extraction and extraction[0] == 'extracting' and extraction[2] is None:
                break
            time.sleep(.2)
        else:
            raise AssertionError(('profile extraction did not release its lease', extraction))
        assert db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s', (window,)).fetchone() == (0,)
        db.execute('UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s', (window,))
        time.sleep(3)
        assert db.execute('SELECT status,attempts,lease_id FROM memory_profile_extraction_jobs WHERE window_id=%s',
                          (window,)).fetchone() == extraction
        # This test-only completed window must not compete with the distinct
        # window-recovery scenario executed later by the same Compose script.
        db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id=%s",
                   (window,))
    finally:
        try:
            requests.post(reflect + 'release', timeout=10)
        except requests.RequestException:
            pass
        requests.post(control + 'release', timeout=10).raise_for_status()
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=ANY(%s) AND status NOT IN ('cleaned','published')", (list(jobs.values()),))
        run_once(db, engine)
        states = dict(db.execute('SELECT app_id,status FROM memory_engine_jobs WHERE job_id=ANY(%s)',
                                 (list(jobs.values()),)).fetchall())
        if states.get(apps[0]) == 'cleaned' and states.get(apps[1]) == 'published':
            break
        time.sleep(.2)
    else:
        raise AssertionError(('retain outcomes', states))
    assert documents[apps[0]] not in engine.recall_document_ids(banks[apps[0]], 'instrument')
    assert documents[apps[1]] in engine.recall_document_ids(banks[apps[1]], 'instrument')
    # Simulate redelivery of the old unknown-outcome job after cleanup. The
    # original operation and document identifiers remain unchanged; admission
    # must recheck A's current policy instead of publishing the stale work.
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",
               (jobs[apps[0]],))
    db.execute("""UPDATE memory_engine_jobs SET status='submitting',lease_id=NULL,lease_until=NULL,
                  document_id=%s,operation_id=%s,next_attempt=clock_timestamp() WHERE job_id=%s""",
               (documents[apps[0]], operations[apps[0]], jobs[apps[0]]))
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s', (jobs[apps[0]],))
        run_once(db, engine)
        replayed = db.execute('SELECT status,document_id,operation_id FROM memory_engine_jobs WHERE job_id=%s',
                              (jobs[apps[0]],)).fetchone()
        assert replayed[0] != 'published', replayed
        if replayed[0] == 'cleaned':
            break
        time.sleep(.2)
    else:
        raise AssertionError(('replayed job did not finish cleanup', replayed))
    assert documents[apps[0]] not in engine.recall_document_ids(banks[apps[0]], 'instrument')
    assert documents[apps[1]] in engine.recall_document_ids(banks[apps[1]], 'instrument')
    context_path = '/sessions/' + sessions[apps[1]]['session_id'] + '/context'
    payload = {'purpose': 'direct_answer', 'query': 'instrument',
               'budget': {'tokens': 512, 'encoding': 'o200k_base'}}
    context = post(rotated, context_path, payload, 'after-held-rotation')
    assert 'viola-pause-b' in context['rendered'] and 'viola-pause-a' not in context['rendered'], context
    denied = requests.post(base + context_path, json=payload, timeout=10,
                           headers={'Authorization': 'Bearer pause-b'})
    assert denied.status_code == 401, denied.text
    print('Real Hindsight: old job and erasure notice replay, B rotation during held retains; A cleaned and B readable')
