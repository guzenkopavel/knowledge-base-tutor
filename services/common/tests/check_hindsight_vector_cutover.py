"""Switch a disposable app between real Hindsight and pgvector search over HTTP.

The Hindsight embedding server is controlled, so this checks routing,
provenance, isolation and cutover, not semantic ranking quality.
"""
from datetime import datetime, timezone
import hashlib
import os
import time

import psycopg
import requests

from services.common.register import register
from services.memory.embedding_coverage import coverage
from services.memory.embedding_cutover import promote
from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight
from services.memory.register_contact import register_contact


apps = ('engine-cutover-a', 'engine-cutover-b')
permissions = ['session.open', 'session.read', 'session.compact', 'event.write', 'memory.search', 'memory.write_explicit', 'owner.manage', 'product.policy']
policies = ['standard', 'read-previous']
engine_config = {'memory_mode': 'standard', 'allowed_memory_policies': policies, 'max_jobs': 4, 'semantic_search': True}
vector_config = {'memory_mode': 'standard', 'allowed_memory_policies': policies, 'max_jobs': 4, 'semantic_search': False,
                 'embeddings': {'enabled': True, 'model_revision': 'minilm', 'dimensions': 384}}
staging_config = {'memory_mode': 'standard', 'allowed_memory_policies': policies, 'max_jobs': 4, 'semantic_search': True,
    'embeddings': {'enabled': True, 'model_revision': 'minilm-next', 'dimensions': 384,
                   'staged': {'model_revision': 'minilm', 'dimensions': 384}}}
real_semantics = os.environ.get('HINDSIGHT_REAL_EMBEDDINGS') == '1'
base = 'http://127.0.0.1:8000/v1'


def registration(app, revision, config):
    return {'app_id': app, 'config_revision': revision, 'config': config, 'tenants': ['studio'],
        'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                       'tenants': ['studio'], 'permissions': permissions}}


def post(app, path, body, key=None):
    response = requests.post(base + path, headers={'Authorization': 'Bearer ' + app} |
        ({'Idempotency-Key': key} if key else {}), json=body, timeout=40)
    assert response.status_code == 200, (app, path, response.status_code, response.text)
    return response.json()


with psycopg.connect('', autocommit=True) as db:
    sessions, refs, distractors = {}, {}, {}
    now = datetime.now(timezone.utc).isoformat()
    for app, text in ((apps[0], 'Я учусь играть на альте'), (apps[1], 'Я учусь играть на виолончели')):
        register(db, registration(app, 1, engine_config))
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
            'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}, {'role': 'agent', 'id': 'app'}]})
        session = post(app, '/sessions', {'client_session': 'same', 'select': {'user': 'u', 'persona': 'p',
            'channel': 'web', 'audience': 'private'}}, 'same-open')
        sessions[app] = session
        event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'same-event',
            'source_id': 'same-source', 'source_rev': 1, 'turn_id': 'same-turn', 'role': 'user',
            'speaker': 'u', 'origin': 'conversation', 'at': now, 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}
        first = post(app, '/sessions/' + session['session_id'] + '/events', event, 'same-event')
        refs[app] = first['source']
        if real_semantics:
            distractor = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'distractor-event',
                'source_id': 'distractor-source', 'source_rev': 1, 'turn_id': 'distractor-turn', 'role': 'user',
                'speaker': 'u', 'origin': 'conversation', 'at': now, 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я пеку хлеб и изучаю рецепты'}}}
            distractors[app] = post(app, '/sessions/' + session['session_id'] + '/events', distractor,
                                    'distractor-event')['source']

    # The rejected input from a paused interval must not reappear when either
    # engine is subsequently rebuilt or reactivated.
    app = apps[0]
    session = sessions[app]
    path = '/sessions/' + session['session_id']
    current = post(app, '/sessions', {'client_session': 'same', 'select': {'user': 'u', 'persona': 'p',
        'channel': 'web', 'audience': 'private'}}, 'pause-current')
    paused = post(app, path + '/commands', {'op': 'set_policy', 'policy_ref': 'read-previous',
        'if_version': current['stamp']['version']}, 'cutover-pause')
    paused_event = {'write_ref': session['write_ref'], 'policy_epoch': paused['stamp']['policy_epoch'],
        'branch_rev': paused['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'paused-event',
        'source_id': 'paused-source', 'source_rev': 1, 'turn_id': 'paused-turn', 'role': 'user',
        'speaker': 'u', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
        'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input',
        'text': 'CUTOVER_PAUSED_SECRET'}}}
    headers = {'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'cutover-paused-event'}
    denied = requests.post(base + path + '/events', headers=headers, json=paused_event, timeout=20)
    assert (denied.status_code, denied.json()['code']) == (403, 'memory_disabled'), denied.text
    resumed = post(app, path + '/commands', {'op': 'set_policy', 'policy_ref': 'standard',
        'if_version': paused['stamp']['version']}, 'cutover-resume')
    session['write_ref'], session['stamp'] = resumed['write_ref'], resumed['stamp']
    late = paused_event | {'write_ref': resumed['write_ref'], 'policy_epoch': resumed['stamp']['policy_epoch']}
    denied = requests.post(base + path + '/events', headers=headers | {'Idempotency-Key': 'cutover-paused-late'},
                           json=late, timeout=20)
    assert (denied.status_code, denied.json()['code']) == (409, 'stale_context'), denied.text

    # Configure real banks before retain. In the normal acceptance suite the
    # embedding server is controlled; the dedicated run uses local MiniLM.
    # Chunks mode avoids requiring a generative LLM for this infrastructure test.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        register_outbox(db)
        rows = db.execute('SELECT source_id FROM memory_engine_jobs WHERE source_id=ANY(%s)',
                          ([refs[a]['id'] for a in apps] + [v['id'] for v in distractors.values()],)).fetchall()
        if len(rows) == len(apps) + len(distractors):
            break
        time.sleep(.1)
    else:
        raise AssertionError(('engine jobs not registered', rows))
    # Other scenarios may have pending work on the shared acceptance install.
    # Hold their existing jobs without modifying them; the real worker uses
    # FOR UPDATE SKIP LOCKED. NO KEY UPDATE still excludes that worker but
    # permits the foreign-key KEY SHARE lock used by embedding task inserts.
    # FOR UPDATE here can block the embedding scheduler on an older app before
    # it reaches this test's jobs, causing an unrelated index timeout.
    other_jobs = psycopg.connect('')
    other_jobs.execute('SELECT job_id FROM memory_engine_jobs WHERE app_id<>ALL(%s) FOR NO KEY UPDATE',
                       (list(apps),)).fetchall()
    engine = Hindsight('http://hindsight:8888')
    banks = db.execute('SELECT DISTINCT bank_id FROM memory_engine_jobs WHERE app_id=ANY(%s)',
                       (list(apps),)).fetchall()
    assert len(banks) == 2, banks
    for (bank,) in banks:
        engine._request('PUT', '/' + bank, {})
        engine._request('PATCH', '/' + bank + '/config', {'updates': {
            'retain_extraction_mode': 'chunks', 'enable_auto_consolidation': False}})
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        run_once(db, engine)
        rows = db.execute('''SELECT app_id,status FROM memory_engine_jobs
          WHERE app_id=ANY(%s) AND source_id=ANY(%s)''',
          (list(apps), [refs[a]['id'] for a in apps] + [v['id'] for v in distractors.values()])).fetchall()
        if len(rows) == len(apps) + len(distractors) and all(row[1] == 'published' for row in rows):
            break
        time.sleep(1)
    else:
        raise AssertionError(('Hindsight retain did not finish', rows))
    query = 'Какой струнный инструмент я изучаю?'
    for text in ('Я учусь играть на альте', 'Я учусь играть на виолончели'):
        assert not db.execute("SELECT to_tsvector('russian',%s) @@ websearch_to_tsquery('russian',%s)",
                              (text, query)).fetchone()[0]

    def check(app):
        other = next(value for value in apps if value != app)
        path = '/sessions/' + sessions[app]['session_id']
        hits = post(app, path + '/recall', {'purpose': 'direct_answer', 'lookup': {'query': query}})['hits']
        ids = {hit['evidence']['ref']['id'] for hit in hits}
        assert refs[app]['id'] in ids and refs[other]['id'] not in ids, hits
        if real_semantics:
            assert hits and hits[0]['evidence']['ref']['id'] == refs[app]['id'], hits
        exact = post(app, path + '/recall', {'purpose': 'direct_answer', 'lookup': {'by_refs': [refs[other]]}})
        assert not exact['hits'], exact

    for app in apps:
        check(app)
    app = apps[0]
    session = sessions[app]
    path = '/sessions/' + session['session_id']
    removed = post(app, path + '/commands', {'op': 'remember', 'area': 'relation',
        'write_ref': session['write_ref'], 'fact': {'field': 'hat', 'kind': 'stated_fact',
        'value': 'красная шляпа'}, 'basis': {'inline': {'id': 'hat-source', 'rev': 1,
        'speaker': 'u', 'origin': 'form', 'at': now, 'modality': 'text',
        'text': 'Мне нравятся красные шляпы'}}}, 'hat')
    before_forget = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
    historical_lookup = {'purpose': 'direct_answer', 'lookup': {'by_refs': [removed['source']]},
                         'view': {'mode': 'known', 'known_at': before_forget}}
    visible_before_forget = post(app, path + '/recall', historical_lookup)
    assert any(hit['evidence']['ref']['id'] == removed['source']['id']
               for hit in visible_before_forget['hits']), visible_before_forget
    register(db, registration(app, 2, staging_config))
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        report = coverage(db, apps[0])
        if report['complete_at_observation'] and report['eligible'] == (3 if real_semantics else 2):
            break
        time.sleep(1)
    else:
        # Capture queue metadata only: source text, vectors and credentials
        # must not leak to test logs. This distinguishes retry/backoff,
        # stale leases and scheduling starvation in the shared installation.
        tasks = db.execute('''SELECT j.app_id,t.model_revision,t.status,count(*),
              min(t.attempts),max(t.attempts),
              count(*) FILTER (WHERE t.lease_until>clock_timestamp()),
              count(*) FILTER (WHERE t.next_attempt>clock_timestamp())
            FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id
            GROUP BY j.app_id,t.model_revision,t.status
            ORDER BY j.app_id,t.model_revision,t.status''').fetchall()
        raise AssertionError(('pgvector index did not complete', report, 'task_counts', tasks))
    # Mutate after the staged snapshot is complete, then require the replacement
    # index to catch up before promotion. The other app remains on Hindsight.
    original = refs[app]
    revised_event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
        'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'same-event-2',
        'source_id': 'same-source', 'source_rev': 2, 'turn_id': 'same-turn', 'role': 'user',
        'speaker': 'u', 'origin': 'conversation', 'at': now, 'modality': 'text'},
        'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я учусь играть на скрипке'}}}
    revision = post(app, path + '/events', revised_event, 'same-event-2')
    refs[app] = revision['source']
    post(app, path + '/commands', {'op': 'forget', 'area': 'relation',
        'if_version': revision['stamp']['version'], 'target': {'source': removed['source']}}, 'forget-hat')
    # An independent plan uses the corrected source as its basis, so it does
    # not introduce another indexing job into this cutover fixture.
    plan = post(app, path + '/commands', {'op': 'remember', 'area': 'relation',
        'write_ref': session['write_ref'], 'fact': {'field': 'concert',
        'value': 'концерт запланирован', 'kind': 'reported_plan', 'outcome': 'planned',
        'when': {'precision': 'day', 'date': '2030-01-05', 'zone': 'UTC'}},
        'basis': {'refs': [refs[app]]}}, 'cutover-plan')
    before_cancel = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
    cancelled = post(app, path + '/commands', {'op': 'revise', 'area': 'relation',
        'write_ref': session['write_ref'], 'record_id': plan['record_id'],
        'if_version': plan['stamp']['version'], 'fact': {'field': 'concert',
        'value': 'концерт отменён', 'kind': 'reported_plan', 'outcome': 'cancelled',
        'when': {'precision': 'day', 'date': '2030-01-05', 'zone': 'UTC'}},
        'basis': {'refs': [refs[app]]}}, 'cutover-cancel')
    after_cancel = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        report = coverage(db, app)
        if report['complete_at_observation'] and report['eligible'] == (2 if real_semantics else 1):
            break
        time.sleep(1)
    else:
        raise AssertionError(('replacement index did not catch up', report))

    def check_redactions():
        # The client can safely retry the same correction on either side of
        # each engine change without creating a second source revision.
        assert post(app, path + '/events', revised_event, 'same-event-2') == revision
        revisions = db.execute('''SELECT count(*) FROM memory_event_revisions r
          JOIN memory_event_sources s USING
            (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)
          WHERE s.service_id=%s AND r.source_rev=2''', (refs[app]['id'],)).fetchone()[0]
        assert revisions == 1, revisions
        for knowledge, expected in ((before_cancel, 'planned'), (after_cancel, 'cancelled')):
            history = post(app, path + '/recall', {'purpose': 'direct_answer',
                'lookup': {'query': 'концерт'}, 'view': {'mode': 'at',
                'valid_at': '2030-01-05T12:00:00Z', 'known_at': knowledge}})
            matching = [hit for hit in history['hits'] if hit.get('record_id') == plan['record_id']]
            assert [(hit['record_rev'], hit['time']['status']) for hit in matching] == [
                (1 if expected == 'planned' else 2, expected)], history
        old = post(app, path + '/recall', {'purpose': 'direct_answer', 'lookup': {'by_refs': [original]}})
        forgotten = post(app, path + '/recall', {'purpose': 'direct_answer',
            'lookup': {'by_refs': [removed['source']]}})
        assert not old['hits'] and not forgotten['hits'], (old, forgotten)
        historical_forgotten = post(app, path + '/recall', historical_lookup)
        assert not historical_forgotten['hits'], historical_forgotten
        historical_search = post(app, path + '/recall', {'purpose': 'direct_answer',
            'lookup': {'query': 'красные шляпы'}, 'view': {'mode': 'known', 'known_at': before_forget}})
        assert all(hit['evidence']['ref']['id'] != removed['source']['id']
                   for hit in historical_search['hits']), historical_search
        hits = post(app, path + '/recall', {'purpose': 'direct_answer',
            'lookup': {'query': 'Какие шляпы мне нравятся?'}})['hits']
        assert all(hit['evidence']['ref']['id'] != removed['source']['id'] for hit in hits), hits
        current = post(app, path + '/recall', {'purpose': 'direct_answer',
            'lookup': {'by_refs': [refs[app]]}})['hits']
        assert [hit['text'] for hit in current] == ['Я учусь играть на скрипке'], current
        skipped = post(app, path + '/recall', {'purpose': 'direct_answer',
            'lookup': {'query': 'CUTOVER_PAUSED_SECRET'}})
        assert not any('CUTOVER_PAUSED_SECRET' in hit['text'] for hit in skipped['hits']), skipped
        assert db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='paused-source'",
                          (app,)).fetchone()[0] == 0

    check_redactions()
    # A checkpoint created before either adapter transition must retain the
    # same continuation, independent of which semantic engine is active.
    for turn in (['same-turn', 'distractor-turn'] if real_semantics else ['same-turn']):
        end = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {
                'event_id': 'cutover-end-' + turn, 'source_id': 'cutover-end-' + turn,
                'source_rev': 1, 'turn_id': turn, 'role': 'agent', 'speaker': 'app',
                'origin': 'conversation', 'at': now, 'modality': 'text'},
                'data': {'kind': 'turn_end'}}}
        ended = post(app, path + '/events', end, 'cutover-end-' + turn)
    compacted = post(app, path + '/compact', {'mode': 'stored',
        'if_version': ended['stamp']['version'], 'max_through_seq': ended['seq'],
        'keep_recent_turns': 0, 'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}, 'cutover-compact')
    assert compacted['checkpoint_id'] and compacted['summary'], compacted

    def check_checkpoint():
        response = requests.get(base + path + '/state', headers={'Authorization': 'Bearer ' + app},
            params={'checkpoint_id': compacted['checkpoint_id']}, timeout=20)
        assert response.status_code == 200, (response.status_code, response.text)
        resumed = response.json()
        for field in ('checkpoint_id', 'summary', 'tail', 'open_calls', 'snapshot_seq'):
            assert resumed[field] == compacted[field], (field, resumed, compacted)

    check_checkpoint()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        report = coverage(db, app)
        if report['complete_at_observation']:
            break
        time.sleep(1)
    else:
        raise AssertionError(('checkpoint fixture index did not catch up', report))
    promoted = promote(db, apps[0], 2)
    assert promoted['active']['model_revision'] == 'minilm' and promoted['eligible'] >= (2 if real_semantics else 1), promoted
    register(db, registration(apps[0], promoted['config_revision'] + 1, vector_config))
    check(apps[0])
    check(apps[1])
    check_redactions()
    check_checkpoint()
    # The old engine must catch up to the correction and tombstone before it
    # can serve the rollback; source validation remains active throughout.
    while register_outbox(db):
        pass
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        run_once(db, engine)
        status = db.execute('''SELECT status FROM memory_engine_jobs
          WHERE app_id=%s AND source_id=%s AND source_rev=2''', (app, refs[app]['id'])).fetchone()
        if status and status[0] == 'published':
            break
        time.sleep(1)
    else:
        raise AssertionError(('Hindsight correction did not publish', status))
    register(db, registration(apps[0], promoted['config_revision'] + 2, engine_config))
    check(apps[0])
    check(apps[1])
    check_redactions()
    check_checkpoint()
    assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                      (apps[1],)).fetchone() == (1, engine_config)
    other_jobs.rollback()
    other_jobs.close()
    print('Partial AC-13: Hindsight to pgvector and back preserve correction, deletion and app isolation: OK')
    print('AC-13: existing checkpoint preserves continuation after cutover and rollback: OK')
    print('AC-13: paused input stays absent after cutover and rollback: OK')
    print('AC-13: a previously visible forgotten source stays absent in historical lookup and search across cutover and rollback: OK')
    if real_semantics:
        print('Semantic rank: actual MiniLM embeddings return the relevant source first with a distractor indexed in both engines: OK')
