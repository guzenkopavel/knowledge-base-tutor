"""Memory proof admission and revocation across the real HTTP boundary."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import uvicorn

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.memory.profile_evidence import issue
from services.user_profile.register_projection import register_projection


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class MemoryProfileHttpTest(unittest.TestCase):
    def test_admission_read_and_revocation_without_notice(self):
        import psycopg
        port = os.environ['TEST_PG_PORT']
        md = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app = 'evidence-profile-http'
        credential = {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                      'tenants': ['studio']}
        with psycopg.connect(md) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}},
                'credential': credential | {'permissions': ['session.open', 'event.write', 'owner.manage', 'profile.evidence', 'profile.confirm_evidence']}})
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                'user': 'u7', 'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with psycopg.connect(pd) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                'credential': credential | {'permissions': ['profile.write', 'profile.manage', 'profile.project', 'profile.confirm']}})
            register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
            register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None,
                'branch': 'main', 'allow_initiative': False})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': md}):
            memory = create_app()
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': pd}):
            profile = TestClient(create_app())
        ms = TestClient(memory)
        h = {'Authorization': 'Bearer ' + app}
        opened = ms.post('/v1/sessions', headers=h | {'Idempotency-Key': 'open'}, json={'client_session': 'c',
            'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}).json()
        saved = ms.post('/v1/sessions/' + opened['session_id'] + '/events', headers=h | {'Idempotency-Key': 'e'},
            json={'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'],
                'branch_rev': opened['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e', 'turn_id': 't',
                'source_id': 's', 'source_rev': 1, 'role': 'user', 'speaker': 'u7', 'origin': 'conversation',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
        self.assertEqual(saved.status_code, 200, saved.text)
        fact = {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'}
        second_event = {'meta': {'event_id': 'e2', 'turn_id': 't2', 'source_id': 's2', 'source_rev': 1,
            'role': 'user', 'speaker': 'u7', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я по-прежнему играю на альте'}}
        second = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
            headers=h | {'Idempotency-Key': 'e2'}, json={'write_ref': opened['write_ref'],
                'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                'event': second_event})
        self.assertEqual(second.status_code, 200, second.text)
        with psycopg.connect(md) as db:
            proof = issue(db, app, 'studio', 'u7', saved.json()['source']['id'], 1, fact, {})
            other = issue(db, app, 'studio', 'u7', second.json()['source']['id'], 1, fact, {})
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(10)
        server = uvicorn.Server(uvicorn.Config(memory, log_level='error'))
        thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.02)
            self.assertTrue(server.started)
            with tempfile.TemporaryDirectory() as tmp:
                routes = Path(tmp) / 'routes.json'
                routes.write_text(json.dumps({app: {'studio': app}}))
                env = {'MEMORY_API_URL': f'http://127.0.0.1:{sock.getsockname()[1]}',
                       'PROFILE_MEMORY_ROUTES_FILE': str(routes)}
                with patch.dict(os.environ, env):
                    claim = {'expected_profile_version': 0, 'input': {'fact': fact,
                        'basis': {'type': 'memory', 'proofs': [proof['proof'], other['proof']]}}}
                    altered = {'expected_profile_version': 0, 'input': claim['input'] | {
                        'fact': fact | {'value': 'скрипка'}}}
                    rejected = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'wrong'}, json=altered)
                    self.assertEqual(rejected.status_code, 422, rejected.text)
                    added = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'claim'}, json=claim)
                    self.assertEqual(added.status_code, 201, added.text)
                    listing = profile.get('/v1/users/u7/claims', headers=h)
                    self.assertEqual([x['fact']['value'] for x in listing.json()['items']], ['альт'])
                    with psycopg.connect(pd) as db:
                        now = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
                    view = {'read_id': 'one', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira',
                        'relation': 'r1', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
                        'as_of': now, 'known_at': now, 'mode': 'live'}
                    response = profile.post('/v1/users/u7/views', headers=h, json=view)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual([x['value'] for x in response.json()['features']], ['альт'])
                    from services.user_profile.memory_admission import check_evidence
                    revoked = []
                    def revoke_during_read(*args, **kwargs):
                        decision = check_evidence(*args, **kwargs)
                        if not revoked:
                            with psycopg.connect(md) as db:
                                db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                           (saved.json()['source']['id'],))
                            revoked.append(True)
                        return decision
                    with patch('services.user_profile.memory_admission.check_evidence', side_effect=revoke_during_read):
                        raced = profile.post('/v1/users/u7/views', headers=h, json=view | {'read_id': 'raced'})
                    self.assertEqual(raced.status_code, 409, raced.text)
                    # A separate live proof still supports the same claim.
                    self.assertEqual(len(profile.get('/v1/users/u7/claims', headers=h).json()['items']), 1)
                    stale = profile.post('/v1/users/u7/views', headers=h, json=view)
                    self.assertEqual(stale.status_code, 409, stale.text)
                    with psycopg.connect(md) as db:
                        db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                   (second.json()['source']['id'],))
                    # The source notice has deliberately not been delivered.
                    self.assertEqual(profile.get('/v1/users/u7/claims', headers=h).json()['items'], [])
                    response = profile.post('/v1/users/u7/views', headers=h, json=view | {'read_id': 'two'})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()['features'], [])
                    third_event = {'meta': second_event['meta'] | {'event_id': 'e3', 'turn_id': 't3', 'source_id': 's3'},
                                   'data': second_event['data']}
                    third = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e3'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': third_event})
                    self.assertEqual(third.status_code, 200, third.text)
                    with psycopg.connect(md) as db:
                        fresh = issue(db, app, 'studio', 'u7', third.json()['source']['id'], 1, fact, {})
                    new_claim = {'expected_profile_version': 1, 'input': {'fact': fact,
                        'basis': {'type': 'memory', 'proofs': [fresh['proof']]}}}
                    created = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'fresh'}, json=new_claim)
                    self.assertEqual(created.status_code, 201, created.text)
                    change = '/v1/users/u7/claims/' + created.json()['claim_id'] + '/changes'
                    forgotten = profile.post(change, headers=h | {'Idempotency-Key': 'forget'}, json={
                        'action': 'forget', 'expected_profile_version': 2, 'expected_revision': 1})
                    self.assertEqual(forgotten.status_code, 200, forgotten.text)
                    replay = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'replay'},
                        json=new_claim | {'expected_profile_version': 3})
                    self.assertEqual(replay.status_code, 422, replay.text)
                    # Two separately accepted user statements can be processed at
                    # different speeds. A job must retain the profile version it
                    # observed, so it cannot overwrite a later explicit edit.
                    later = []
                    for number in (4, 5):
                        meta = second_event['meta'] | {'event_id': f'e{number}', 'turn_id': f't{number}',
                                                       'source_id': f's{number}'}
                        response = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': f'e{number}'}, json={'write_ref': opened['write_ref'],
                                'policy_epoch': opened['stamp']['policy_epoch'],
                                'branch_rev': opened['stamp']['branch_rev'],
                                'event': {'meta': meta, 'data': second_event['data']}})
                        self.assertEqual(response.status_code, 200, response.text)
                        with psycopg.connect(md) as db:
                            later.append(issue(db, app, 'studio', 'u7', response.json()['source']['id'], 1, fact, {}))
                    new_claim = {'expected_profile_version': 3, 'input': {'fact': fact,
                        'basis': {'type': 'memory', 'proofs': [later[0]['proof']]}}}
                    created = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'before-edit'}, json=new_claim)
                    self.assertEqual(created.status_code, 201, created.text)
                    change = '/v1/users/u7/claims/' + created.json()['claim_id'] + '/changes'
                    corrected = profile.post(change, headers=h | {'Idempotency-Key': 'edit'}, json={
                        'action': 'replace', 'expected_profile_version': 4, 'expected_revision': 1,
                        'input': {'fact': fact | {'value': 'скрипка'}, 'basis': {'type': 'setting', 'form_id': 'corrected'}}})
                    self.assertEqual(corrected.status_code, 200, corrected.text)
                    late = {'expected_profile_version': 4, 'input': {'fact': fact,
                        'basis': {'type': 'memory', 'proofs': [later[1]['proof']]}}}
                    stale = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'late'}, json=late)
                    self.assertEqual(stale.status_code, 409, stale.text)
                    self.assertEqual(stale.json()['code'], 'version_conflict')
                    listing = profile.get('/v1/users/u7/claims', headers=h)
                    self.assertEqual([x['fact']['value'] for x in listing.json()['items']], ['скрипка'])
                    meta = second_event['meta'] | {'event_id': 'e6', 'turn_id': 't6', 'source_id': 's6'}
                    sixth = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e6'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': {'meta': meta, 'data': second_event['data']}})
                    self.assertEqual(sixth.status_code, 200, sixth.text)
                    with psycopg.connect(md) as db:
                        race_proof = issue(db, app, 'studio', 'u7', sixth.json()['source']['id'], 1, fact, {})
                    from services.user_profile.memory_admission import check_ingest
                    revoked_write = []
                    def revoke_during_write(*args, **kwargs):
                        result = check_ingest(*args, **kwargs)
                        if not revoked_write:
                            with psycopg.connect(md) as db:
                                db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                           (sixth.json()['source']['id'],))
                            revoked_write.append(True)
                        return result
                    with patch('services.user_profile.memory_admission.check_ingest', side_effect=revoke_during_write):
                        response = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'write-race'},
                            json={'expected_profile_version': 5, 'input': {'fact': fact,
                                  'basis': {'type': 'memory', 'proofs': [race_proof['proof']]}}})
                    self.assertEqual(response.status_code, 503, response.text)
                    listing = profile.get('/v1/users/u7/claims', headers=h)
                    self.assertEqual([x['fact']['value'] for x in listing.json()['items']], ['скрипка'])
                    from services.user_profile.publish_dictionary import publish_dictionary
                    with psycopg.connect(pd) as db:
                        fields = db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current',
                                            (app,)).fetchone()[0]
                        fields = [entry | {'accept_hypothesis': True} if entry['field'] == 'human.goal' else entry
                                  for entry in fields]
                        publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': fields})
                    meta = second_event['meta'] | {'event_id': 'e7', 'turn_id': 't7', 'source_id': 's7'}
                    seventh = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e7'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': {'meta': meta, 'data': second_event['data']}})
                    self.assertEqual(seventh.status_code, 200, seventh.text)
                    hypothesis = {'field': 'human.goal', 'value': 'освоить альт', 'kind': 'hypothesis'}
                    with psycopg.connect(md) as db:
                        proposal = issue(db, app, 'studio', 'u7', seventh.json()['source']['id'], 1, hypothesis, {})
                    candidate = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'candidate'},
                        json={'expected_profile_version': 6, 'input': {'fact': hypothesis,
                              'basis': {'type': 'memory', 'proofs': [proposal['proof']]}}})
                    self.assertEqual(candidate.status_code, 201, candidate.text)
                    path = '/v1/users/u7/claims/' + candidate.json()['claim_id'] + '/changes'
                    command = {'action': 'confirm', 'expected_profile_version': 7, 'expected_revision': 1}
                    # Confirmation may not replace a revocable Memory proof
                    # with an independent setting until the distributed commit
                    # is serialized with source revocation.
                    uncertain = profile.post(path, headers=h | {'Idempotency-Key': 'confirm'}, json=command)
                    self.assertEqual(uncertain.status_code, 503, uncertain.text)
                    with psycopg.connect(md) as db:
                        version = db.execute('SELECT version FROM memory_subject_versions WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)',
                                             (app, 'studio', 'u7')).fetchone()[0]
                    forgotten = ms.post('/v1/sessions/' + opened['session_id'] + '/commands',
                        headers=h | {'Idempotency-Key': 'forget-confirmed-source'}, json={
                            'op': 'forget', 'area': 'relation', 'if_version': version,
                            'target': {'source': seventh.json()['source']}})
                    self.assertEqual(forgotten.status_code, 200, forgotten.text)
                    repeated = profile.post(path, headers=h | {'Idempotency-Key': 'confirm'}, json=command)
                    self.assertEqual(repeated.status_code, 503, repeated.text)
                    items = profile.get('/v1/users/u7/claims', headers=h).json()['items']
                    self.assertFalse(any(x['fact']['field'] == 'human.goal' for x in items))
                    # A temporary authority outage after commit must not cause
                    # the same intention to create a second claim on retry.
                    meta = second_event['meta'] | {'event_id': 'e8', 'turn_id': 't8', 'source_id': 's8'}
                    eighth = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e8'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': {'meta': meta, 'data': second_event['data']}})
                    self.assertEqual(eighth.status_code, 200, eighth.text)
                    recovered_fact = {'field': 'human.name', 'value': 'Лина', 'kind': 'stated_fact'}
                    with psycopg.connect(md) as db:
                        recovered_proof = issue(db, app, 'studio', 'u7', eighth.json()['source']['id'],
                                                1, recovered_fact, {})
                    recover_command = {'expected_profile_version': 7, 'input': {'fact': recovered_fact,
                        'basis': {'type': 'memory', 'proofs': [recovered_proof['proof']]}}}
                    from services.user_profile.memory_evidence_client import EvidenceUnavailable
                    attempts = []
                    def lose_second_check(*args, **kwargs):
                        attempts.append(True)
                        if len(attempts) == 2:
                            raise EvidenceUnavailable()
                        return check_ingest(*args, **kwargs)
                    with patch('services.user_profile.memory_admission.check_ingest', side_effect=lose_second_check):
                        uncertain = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'recover'},
                                                 json=recover_command)
                    self.assertEqual(uncertain.status_code, 503, uncertain.text)
                    recovered = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'recover'},
                                             json=recover_command)
                    self.assertEqual(recovered.status_code, 201, recovered.text)
                    self.assertEqual(recovered.json()['profile_version'], 8)
                    listing = profile.get('/v1/users/u7/claims', headers=h)
                    self.assertEqual(sum(x['fact']['field'] == 'human.name' for x in listing.json()['items']), 1)
                    # Revocation before the authority orders confirmation must
                    # never yield a new independent setting, even before notice.
                    meta = second_event['meta'] | {'event_id': 'e9', 'turn_id': 't9', 'source_id': 's9'}
                    ninth = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e9'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': {'meta': meta, 'data': second_event['data']}})
                    self.assertEqual(ninth.status_code, 200, ninth.text)
                    with psycopg.connect(md) as db:
                        blocked_proof = issue(db, app, 'studio', 'u7', ninth.json()['source']['id'], 1, hypothesis, {})
                    blocked = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'blocked-candidate'},
                        json={'expected_profile_version': 8, 'input': {'fact': hypothesis,
                              'basis': {'type': 'memory', 'proofs': [blocked_proof['proof']]}}})
                    self.assertEqual(blocked.status_code, 201, blocked.text)
                    with psycopg.connect(md) as db:
                        db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                   (ninth.json()['source']['id'],))
                    blocked_path = '/v1/users/u7/claims/' + blocked.json()['claim_id'] + '/changes'
                    denied = profile.post(blocked_path, headers=h | {'Idempotency-Key': 'blocked-confirm'},
                        json={'action': 'confirm', 'expected_profile_version': 9, 'expected_revision': 1})
                    self.assertEqual(denied.status_code, 503, denied.text)
                    with psycopg.connect(pd) as db:
                        status = db.execute("SELECT r.state FROM user_profile_claims c JOIN user_profile_claim_revisions r ON (c.claim_id,c.current_revision)=(r.claim_id,r.revision) WHERE c.claim_id=%s",
                                            (blocked.json()['claim_id'],)).fetchone()[0]
                    self.assertEqual(status, 'candidate')
                    # A correction after the authority receipt still wins the
                    # owner's compare-and-swap; an old receipt cannot overwrite it.
                    meta = second_event['meta'] | {'event_id': 'e10', 'turn_id': 't10', 'source_id': 's10'}
                    tenth = ms.post('/v1/sessions/' + opened['session_id'] + '/events',
                        headers=h | {'Idempotency-Key': 'e10'}, json={'write_ref': opened['write_ref'],
                            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
                            'event': {'meta': meta, 'data': second_event['data']}})
                    self.assertEqual(tenth.status_code, 200, tenth.text)
                    with psycopg.connect(md) as db:
                        edit_proof = issue(db, app, 'studio', 'u7', tenth.json()['source']['id'], 1, hypothesis, {})
                    candidate2 = profile.post('/v1/users/u7/claims', headers=h | {'Idempotency-Key': 'edit-candidate'},
                        json={'expected_profile_version': 9, 'input': {'fact': hypothesis,
                              'basis': {'type': 'memory', 'proofs': [edit_proof['proof']]}}})
                    self.assertEqual(candidate2.status_code, 201, candidate2.text)
                    path2 = '/v1/users/u7/claims/' + candidate2.json()['claim_id'] + '/changes'
                    edited = profile.post(path2, headers=h | {'Idempotency-Key': 'direct-edit'},
                        json={'action': 'replace', 'expected_profile_version': 10, 'expected_revision': 1,
                              'input': {'fact': hypothesis | {'kind': 'stated_fact', 'value': 'другая цель'},
                                        'basis': {'type': 'setting', 'form_id': 'direct-goal'}}})
                    self.assertEqual(edited.status_code, 200, edited.text)
                    stale = profile.post(path2, headers=h | {'Idempotency-Key': 'stale-confirm'},
                        json={'action': 'confirm', 'expected_profile_version': 10, 'expected_revision': 1})
                    self.assertEqual(stale.status_code, 409, stale.text)
                    listing = profile.get('/v1/users/u7/claims', headers=h).json()['items']
                    self.assertTrue(any(x['fact']['value'] == 'другая цель' for x in listing))
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            sock.close()
