#!/bin/sh
# Disposable project and volumes, dedicated ports and test-only passwords.
set -eu
python3 -c 'import yaml' || { echo 'Compose acceptance requires PyYAML in host python3' >&2; exit 1; }
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-bootstrap-test-$$"
state_file=$(mktemp -t companion-session.XXXXXX)
restart_file=$(mktemp -t companion-restart.XXXXXX)
checkpoint_file=$(mktemp -t companion-checkpoint.XXXXXX)
profile_pages_file=$(mktemp -t companion-profile-pages.XXXXXX)
independent_file=$(mktemp -t companion-profile-independent.XXXXXX)
routes_file=$(mktemp -t companion-profile-routes.XXXXXX)
memory_routes_file=$(mktemp -t companion-memory-routes.XXXXXX)
recovery_file=$(mktemp -t companion-confirmation-recovery.XXXXXX)
proxy_override=$(mktemp -t companion-profile-proxy.XXXXXX)
printf '%s\n' 'services:' '  memory:' '    environment:' '      USER_PROFILE_API_URL: http://127.0.0.1:19010' > "$proxy_override"
printf '%s\n' '{"notice-net":{"studio":"notice-net-profile"},"recovery-net":{"studio":"recovery-net-token"},"delegation-net":{"studio":"delegation-net-token"}}' > "$routes_file"
printf '%s\n' '{"notice-net":{"studio":"notice-net-memory"},"delegation-net":{"studio":"delegation-net-token"},"tenant-personas":{"studio":"tenant-personas-studio","second":"tenant-personas-second"}}' > "$memory_routes_file"
export PROFILE_MEMORY_ROUTES_FILE="$routes_file"
export MEMORY_PROFILE_ROUTES_FILE="$memory_routes_file"
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export COMPACT_LLM_URL=http://127.0.0.1:19009/v1/chat/completions COMPACT_LLM_MODEL=test COMPACT_LLM_API_KEY=test
# Health check only: the test never invokes an external model or embeddings.
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test-model HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test-embedding
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
set -- $(python3 -c 'import socket; ss=[socket.socket() for _ in range(3)]; [s.bind(("127.0.0.1",0)) for s in ss]; print(*[s.getsockname()[1] for s in ss]); [s.close() for s in ss]')
export MEMORY_PORT="$1" USER_PROFILE_PORT="$2" AGENT_PROFILE_PORT="$3"
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -p "$project" "$@"; }
cleanup() { compose --profile engine-worker --profile profile-notifier down --volumes --remove-orphans >/dev/null 2>&1 || true; rm -f "$state_file" "$restart_file" "$checkpoint_file" "$profile_pages_file" "$independent_file" "$routes_file" "$memory_routes_file" "$recovery_file" "$proxy_override"; }
trap cleanup EXIT HUP INT TERM
compose up -d --build --wait --wait-timeout 180
compose exec -T memory python -m services.memory.legacy_time_audit
compose cp "$root/services/common/tests/fake_compact_server.py" memory:/tmp/fake_compact_server.py
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not start')"
compose exec -T memory python -c "import urllib.request; urllib.request.urlopen('http://hindsight:8888/health', timeout=5)"
compose exec -T memory python - create < "$root/services/common/tests/check_hindsight_bootstrap.py"
compose exec -T memory python - create < "$root/services/common/tests/check_hindsight_transport.py"
compose restart hindsight
compose up -d --no-deps --wait --wait-timeout 180 hindsight
compose exec -T memory python - verify < "$root/services/common/tests/check_hindsight_bootstrap.py"
compose exec -T memory python - verify < "$root/services/common/tests/check_hindsight_transport.py"
compose exec -T user-profile python -c "import socket; import sys;
try: socket.getaddrinfo('hindsight',8888)
except socket.gaierror: sys.exit(0)
sys.exit('unexpected Hindsight access')"
compose exec -T agent-profile node -e "require('dns').lookup('hindsight', e => process.exit(e ? 0 : 1))"
compose exec -T memory python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T memory python - < "$root/services/common/tests/check_operator_cli.py"
compose exec -T user-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T user-profile python -m services.user_profile.cutover_audit a | python3 -c 'import json,sys; x=json.load(sys.stdin); assert x["authorizes_cutover"] is False; assert all(type(x[k]) is int and x[k] >= 0 for k in ("unresolved_confirmations", "undelivered_notices", "active_notice_leases", "database_prepared_transactions", "unconfirmed_commit_times", "commit_time_errors"))'
compose run --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T memory python - memory < "$root/services/common/tests/check_tenant_personas_network.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_tenant_personas_network.py"
compose exec -T memory python - exercise < "$root/services/common/tests/check_tenant_personas_network.py"
python3 "$root/services/common/tests/check_profile_interaction_http.py"
compose exec -T memory python - memory < "$root/services/common/tests/check_compose_profile_delegation.py"
compose exec -T user-profile python - user-profile < "$root/services/common/tests/check_compose_profile_delegation.py"
docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$proxy_override" -p "$project" up -d --no-deps --wait memory
compose cp "$root/services/common/tests/compose_drop_profile_response.py" memory:/tmp/compose_drop_profile_response.py
compose exec -d -T memory python /tmp/compose_drop_profile_response.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19010),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('profile response proxy did not start')"
compose exec -T memory python - lost < "$root/services/common/tests/check_compose_profile_delegation.py"
compose exec -T user-profile python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 assert db.execute("SELECT count(*) FROM user_profile_claims WHERE app_id='delegation-net'").fetchone()[0] == 1
 assert db.execute("SELECT count(*) FROM user_profile_delegated_receipts WHERE app_id='delegation-net' AND operation='addUserClaim'").fetchone()[0] == 1
print('Compose delegated claim: one owner claim and receipt after lost response: OK')
PY
compose stop memory
compose exec -T user-profile python - <<'PY'
from datetime import datetime,timezone
import requests
instant=datetime.now(timezone.utc).isoformat()
body={'read_id':'dependency-down','scope':{'tenant':'studio','user':'u','persona':'p',
      'relation':'r','channel':'web','audience':'private','scene':None,'branch':'main'},
      'as_of':instant,'known_at':instant,'mode':'live','purpose':'direct_answer'}
response=requests.post('http://127.0.0.1:8000/v1/users/u/views',json=body,
    headers={'Authorization':'Bearer delegation-net-token'},timeout=30)
assert response.status_code==503,(response.status_code,response.text)
assert 'виолончель' not in response.text,response.text
print('Compose User Profile: unavailable mandatory Memory evidence fails closed: OK')
PY
compose up -d --no-deps --wait memory
compose exec -T memory python - independent < "$root/services/common/tests/check_compose_profile_delegation.py"
compose cp "$root/services/common/tests/fake_compact_server.py" memory:/tmp/fake_compact_server.py
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not restart')"
compose stop profile-confirmation-recovery
compose exec -T memory python - > "$recovery_file" <<'PY'
from datetime import datetime, timezone
import hashlib, json, requests, psycopg
from services.common.register import register
from services.memory.register_contact import register_contact
from services.memory.profile_evidence import issue
from services.user_profile.confirmation_journal import canonical_hash, intent_id
app='recovery-net'; token='recovery-net-token'; scope=(app,'studio','u')
with psycopg.connect('') as db:
 register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
  'config':{'memory_mode':'standard','profile_evidence':{'enabled':True}},
  'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'profile',
   'permissions':['session.open','event.write','profile.evidence','profile.confirm_evidence'],'tenants':['studio']}})
 register_contact(db,{'app_id':app,'tenant':'studio','principal':'profile','user':'u','persona':'p',
  'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
h={'Authorization':'Bearer '+token}; root='http://127.0.0.1:8000/v1'
session=requests.post(root+'/sessions',headers=h | {'Idempotency-Key':'open'},json={
 'client_session':'c','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},timeout=10)
session.raise_for_status(); s=session.json()
event=requests.post(root+'/sessions/'+s['session_id']+'/events',headers=h | {'Idempotency-Key':'event'},json={
 'write_ref':s['write_ref'],'policy_epoch':s['stamp']['policy_epoch'],'branch_rev':s['stamp']['branch_rev'],
 'event':{'meta':{'event_id':'e','turn_id':'t','source_id':'s','source_rev':1,'role':'user','speaker':'u',
 'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
 'data':{'kind':'message','stage':'final_input','text':'Тестовая цель'}}},timeout=10)
event.raise_for_status()
fact={'field':'human.goal','value':'тест','kind':'hypothesis'}
with psycopg.connect('') as db:
 proof=issue(db,app,'studio','u',event.json()['source']['id'],1,fact,{})['proof']
payload={'user':'u','intent_id':intent_id(scope,'owner','key'),'claim_id':'claim','claim_revision':1,
 'profile_version':1,'fact':fact,'qualifier':{},'proofs':[proof]}
prepared=requests.post(root+'/internal/evidence/prepare-confirmation',headers=h | {
 'X-Expected-App':app,'X-Expected-Tenant':'studio'},json=payload,timeout=10)
prepared.raise_for_status(); assert prepared.json()=={'state':'prepared'}
print(json.dumps({'digest':canonical_hash(payload).hex(),'proof':proof,'fact':fact}))
PY
compose exec -T -e RECOVERY_TEST_PAYLOAD="$(cat "$recovery_file")" user-profile python - <<'PY'
import hashlib, json, os, psycopg
from services.common.register import register as register_app
from services.user_profile.confirmation_journal import canonical_hash, register
digest=bytes.fromhex(json.loads(os.environ['RECOVERY_TEST_PAYLOAD'])['digest'])
with psycopg.connect('') as db:
 register_app(db,{'app_id':'recovery-net','config_revision':1,'tenants':['studio'],'config':{},
  'credential':{'sha256':hashlib.sha256(b'recovery-net-token').hexdigest(),'principal':'owner',
   'permissions':['profile.write','profile.manage','profile.confirm'],'tenants':['studio']}})
 with db.transaction():
  register(db,('recovery-net','studio','u'),'owner','key','claim',canonical_hash('command'),digest)
PY
compose up -d --no-deps profile-confirmation-recovery
compose exec -T user-profile python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  row=db.execute("SELECT decision,resolved_at IS NOT NULL FROM user_profile_confirmation_decisions WHERE app_id='recovery-net'").fetchone()
 if row == ('abort',True):
  print('Compose confirmation recovery: prepared operation aborted through Memory HTTP after worker restart: OK')
  break
 time.sleep(1)
else:
 raise RuntimeError('confirmation recovery did not resolve the prepared operation')
PY
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 assert db.execute("SELECT count(*) FROM pg_prepared_xacts WHERE database=current_database() AND gid LIKE 'pc1-%'").fetchone()[0]==0
 assert db.execute("SELECT count(*) FROM memory_profile_prepared_aborts WHERE app_id='recovery-net'").fetchone()[0]==1
PY
compose stop profile-confirmation-recovery
compose exec -T -e RECOVERY_TEST_PAYLOAD="$(cat "$recovery_file")" user-profile python - <<'PY'
import hashlib, json, os, requests, psycopg
from unittest.mock import patch
from services.common.register import register
from services.common.register_subject import register_subject
from services.common.identity import PostgresCredentialRegistry
from services.user_profile.publish_dictionary import publish_dictionary
from services.user_profile import confirmation_coordinator
from services.user_profile.memory_evidence_client import EvidenceUnavailable
app='recovery-net'; token='recovery-net-token'; payload=json.loads(os.environ['RECOVERY_TEST_PAYLOAD'])
with psycopg.connect('') as db:
 register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
  'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'owner',
   'permissions':['profile.write','profile.manage','profile.confirm'],'tenants':['studio']}})
 register_subject(db,{'app_id':app,'tenant':'studio','principal':'owner','user':'u'})
 fields=db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current',(app,)).fetchone()[0]
 fields=[entry | {'accept_hypothesis':True} if entry['field']=='human.goal' else entry for entry in fields]
 publish_dictionary(db,{'app_id':app,'expected_revision':1,'fields':fields})
h={'Authorization':'Bearer '+token}; root='http://127.0.0.1:8000/v1'
created=requests.post(root+'/users/u/claims',headers=h | {'Idempotency-Key':'recovery-claim'},
 json={'expected_profile_version':0,'input':{'fact':payload['fact'],
 'basis':{'type':'memory','proofs':[payload['proof']]}}},timeout=10)
created.raise_for_status(); claim=created.json()['claim_id']
identity=PostgresCredentialRegistry(lambda:psycopg.connect('')).authenticate('Bearer '+token)
with patch.object(confirmation_coordinator,'resolve',side_effect=EvidenceUnavailable()):
 try:
  confirmation_coordinator.confirm(lambda:psycopg.connect(''),identity,'u',claim,
   {'action':'confirm','expected_profile_version':1,'expected_revision':1},'restart-commit',None)
  raise AssertionError('unresolved commit unexpectedly acknowledged')
 except EvidenceUnavailable:
  pass
with psycopg.connect('') as db:
 assert db.execute("SELECT decision,resolved_at FROM user_profile_confirmation_decisions WHERE app_id=%s AND claim_id=%s",(app,claim)).fetchone()==('commit',None)
 assert db.execute('''SELECT r.state FROM user_profile_claims c JOIN user_profile_claim_revisions r
  ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision) WHERE c.claim_id=%s''',(claim,)).fetchone()==('active',)
print('committed Profile revision with unresolved Memory participant')
PY
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 assert db.execute("SELECT count(*) FROM pg_prepared_xacts WHERE database=current_database() AND gid LIKE 'pc1-%'").fetchone()[0]==1
PY
compose restart memory user-profile
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not restart')"
compose up -d --no-deps profile-confirmation-recovery
compose exec -T user-profile python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  row=db.execute("SELECT decision,resolved_at IS NOT NULL FROM user_profile_confirmation_decisions WHERE app_id='recovery-net' AND decision='commit'").fetchone()
 if row==('commit',True):
  print('Compose confirmation recovery: commit resolved after Memory and Profile restart: OK')
  break
 time.sleep(1)
else: raise RuntimeError('committed confirmation was not recovered')
PY
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 assert db.execute("SELECT count(*) FROM pg_prepared_xacts WHERE database=current_database() AND gid LIKE 'pc1-%'").fetchone()[0]==0
 assert db.execute("SELECT count(*) FROM memory_profile_prepared_receipts WHERE app_id='recovery-net'").fetchone()[0]==1
PY
python3 - <<'PY'
import json, os, urllib.request, urllib.error
for service, name in [('memory', 'MEMORY_PORT'), ('user-profile', 'USER_PROFILE_PORT'), ('agent-profile', 'AGENT_PROFILE_PORT')]:
    url = 'http://127.0.0.1:' + os.environ[name] + '/_internal/auth-check'
    for app in ('a', 'b'):
        req = urllib.request.Request(url, headers={'Authorization': 'Bearer bootstrap-' + app})
        with urllib.request.urlopen(req, timeout=5) as response:
            result = json.load(response)
        assert result['app_id'] == app and result['tenants'] == ['studio'], (service, result)
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers={'Authorization': 'Bearer unknown'}), timeout=5)
    except urllib.error.HTTPError as error:
        assert error.code == 401, (service, error.code)
    else:
        raise AssertionError(service + ' accepted unknown credential')
print('Compose bootstrap: three services, two application identities, unknown credential rejection: OK')
PY

python3 "$root/services/common/tests/check_bootstrap_scopes.py" before
python3 "$root/services/common/tests/check_bootstrap_sessions.py" before "$state_file"
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
    assert db.execute('''INSERT INTO memory_record_cursors
      (cursor_id,app_id,tenant_id,principal,session_id,version,policy_epoch,branch_rev,after_record_id,expires_at,
       credential_digest,config_revision,grant_fingerprint)
      SELECT 'housekeeping-probe',app_id,tenant_id,'probe',session_id,0,0,branch_rev,'',
             clock_timestamp()-interval '1 minute',decode(repeat('00',32),'hex'),1,decode(repeat('00',32),'hex')
      FROM memory_sessions LIMIT 1 RETURNING cursor_id''').fetchone()
PY
compose restart memory-housekeeping
compose exec -T memory python - <<'PY'
import time
import psycopg
for _ in range(30):
    with psycopg.connect('') as db:
        found = db.execute("SELECT 1 FROM memory_record_cursors WHERE cursor_id='housekeeping-probe'").fetchone()
    if not found:
        print('Compose housekeeping: expired cursor removed by worker: OK')
        break
    time.sleep(1)
else:
    raise RuntimeError('housekeeping did not remove expired cursor')
PY
python3 "$root/services/common/tests/check_bootstrap_memory_flow.py"
compose exec -T memory python -m services.memory.operations_status a | python3 -c '
import json,sys
result=json.load(sys.stdin)
assert result["app_id"]=="a" and set(result)=={"app_id","queues","cleanup","window_retries","embedding_work"},result
assert set(result["window_retries"])=={"waiting","max_retry_count","max_wait_seconds"},result
assert set(result["embedding_work"])=={"ready_attempted","active_leases","max_attempts"},result
assert all(set(item)=={"kind","status","count","oldest_age_seconds"} for item in result["queues"]),result
assert set(result["cleanup"])=={"pending","pending_unknown_start","oldest_pending_seconds","completed_samples","max_last_duration_seconds"},result
print("Memory operations status: Compose CLI returns per-app aggregate counters: OK")
'
compose exec -T memory python - < "$root/services/common/tests/check_commit_boundary_network.py"
compose stop memory-housekeeping
compose exec -T memory python - <<'PY'
import psycopg
from services.memory.commit_clock import stage_transaction
with psycopg.connect('') as db:
    missing = stage_transaction(db)
    db.rollback()
with psycopg.connect('') as db:
    db.execute("INSERT INTO memory_commit_ledger(transaction_id,staged_at) VALUES (%s::xid8,'2000-01-02T00:00:00Z')", (missing,))
with psycopg.connect('') as db:
    txid = stage_transaction(db)
    db.execute("UPDATE memory_commit_ledger SET staged_at='2000-01-01T00:00:00Z' WHERE transaction_id=%s::xid8", (txid,))
with psycopg.connect('') as db:
    assert db.execute("SELECT committed_at IS NULL FROM memory_commit_ledger WHERE transaction_id=%s::xid8", (txid,)).fetchone()[0]
PY
compose start memory-housekeeping
compose exec -T memory python - <<'PY'
import time
import psycopg
for _ in range(30):
    with psycopg.connect('') as db:
        tracked, captured = db.execute('''SELECT count(*),count(l.committed_at)
          FROM memory_record_revisions r JOIN memory_commit_ledger l
            ON l.transaction_id=r.commit_transaction''').fetchone()
        probe = db.execute("SELECT committed_at IS NOT NULL FROM memory_commit_ledger WHERE staged_at='2000-01-01T00:00:00Z'").fetchone()
        quarantined = db.execute("SELECT committed_at IS NULL AND capture_error IS NOT NULL FROM memory_commit_ledger WHERE staged_at='2000-01-02T00:00:00Z'").fetchone()
    if tracked and tracked == captured and probe and probe[0] and quarantined and quarantined[0]:
        print('Compose housekeeping: unresolved transaction quarantined; subsequent timestamp captured: OK')
        break
    time.sleep(1)
else:
    raise RuntimeError('housekeeping did not capture record commit timestamps')
PY
python3 "$root/services/common/tests/check_memory_two_writers.py"
python3 "$root/services/common/tests/check_bootstrap_profile_flow.py"
python3 "$root/services/common/tests/check_bootstrap_profile_independent.py" before "$independent_file"
compose exec -T user-profile python - <<'PY'
import psycopg
from services.user_profile.imports import provision
item = {'fact': {'field': 'music.instrument', 'kind': 'stated_fact', 'value': 'виолончель'},
        'basis': {'type': 'import', 'import_id': 'network-import', 'item_id': 'independent', 'source_revision': 1}}
with psycopg.connect() as db:
    provision(db, {'app_id': 'c', 'tenant': 'studio', 'user': 'u9', 'principal': 'backend', 'input': item})
PY
python3 "$root/services/common/tests/check_bootstrap_profile_independent.py" imported "$independent_file"
compose exec -T user-profile python - <<'PY'
import psycopg
from services.user_profile.imports import revoke
with psycopg.connect() as db:
    revoke(db, {'app_id': 'c', 'tenant': 'studio', 'user': 'u9', 'import_id': 'network-import',
                'item_id': 'independent', 'source_revision': 1})
PY
python3 "$root/services/common/tests/check_bootstrap_profile_independent.py" revoked "$independent_file"
python3 "$root/services/common/tests/check_bootstrap_profile_pages.py" before "$profile_pages_file"
compose exec -T user-profile python - <<'PY'
import psycopg
from services.user_profile.publish_dictionary import publish_dictionary
with psycopg.connect() as db:
    fields = db.execute("SELECT fields FROM profile_dictionary_revisions WHERE app_id='c' AND is_current").fetchone()[0]
    fields = [field | {'allowed_values': ['другая-тема']} if field['field'] == 'human.interest' else field for field in fields]
    assert publish_dictionary(db, {'app_id': 'c', 'expected_revision': 2, 'fields': fields}) == 3
PY
python3 "$root/services/common/tests/check_bootstrap_profile_pages.py" after "$profile_pages_file"
python3 "$root/services/common/tests/check_bootstrap_persona_flow.py"
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js sql b
compose run --rm --no-deps -T prepare-agent-profile
compose restart agent-profile
compose exec -T agent-profile node -e "const {Client}=require('./services/agent-profile/node_modules/pg'); (async()=>{const c=new Client(); await c.connect(); const r=await c.query(\"SELECT app_id,adapter FROM agent_profile_app_adapters WHERE app_id IN ('a','b') ORDER BY app_id\"); await c.end(); if(JSON.stringify(r.rows)!==JSON.stringify([{app_id:'a',adapter:'payload'},{app_id:'b',adapter:'sql'}])) process.exit(1)})().catch(()=>process.exit(1))"
python3 "$root/services/common/tests/check_bootstrap_persona_cutover.py"
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js payload b
python3 "$root/services/common/tests/check_bootstrap_persona_cutover.py"
python3 "$root/services/common/tests/check_memory_restart.py" before "$restart_file"
python3 "$root/services/common/tests/check_checkpoint_restart.py" before "$checkpoint_file"
python3 "$root/services/common/tests/check_compact_late_delivery.py"
compose restart memory
python3 "$root/services/common/tests/check_memory_restart.py" after "$restart_file"
python3 "$root/services/common/tests/check_checkpoint_restart.py" after "$checkpoint_file"
set -- $(python3 -c 'import json,sys; r=json.load(open(sys.argv[1]))["receipt"]; print(r["stamp"]["version"],r["record_id"])' "$restart_file")
compose exec -T memory python - "$1" "$2" < "$root/services/common/tests/check_memory_restart_outbox.py"
python3 "$root/services/common/tests/check_live_kind_network.py"
python3 "$root/services/common/tests/check_contact_turn_boundary_network.py"
python3 "$root/services/common/tests/check_persona_memory_network.py"
python3 "$root/services/common/tests/check_context_tail_network.py"
. "$root/services/common/tests/check_notice_workers_compose.sh"
compose exec -T memory python - < "$root/services/common/tests/revoke_bootstrap.py"
compose exec -T user-profile python - < "$root/services/common/tests/revoke_bootstrap.py"
compose run --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/revoke_bootstrap.py"
python3 "$root/services/common/tests/check_bootstrap_scopes.py" after
python3 "$root/services/common/tests/check_bootstrap_sessions.py" after "$state_file"
compose --profile engine-worker up -d --build memory-engine-worker
compose exec -T memory python - <<'PY'
import time
import psycopg
for _ in range(60):
    with psycopg.connect('') as connection:
        count,submitted = connection.execute('''SELECT count(*),count(*) FILTER
          (WHERE status IN ('polling','published','cleanup','cleaned')) FROM memory_engine_jobs''').fetchone()
    if count and submitted:
        print('Compose engine worker: registered and submitted:', count, submitted)
        break
    time.sleep(1)
else:
    raise RuntimeError('engine worker did not submit an eligible revision')
PY
compose stop memory-engine-worker memory-housekeeping memory agent-profile hindsight
python3 - <<'PY'
from datetime import datetime, timezone
import json, os, urllib.error, urllib.parse, urllib.request
url = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/dictionary'
request = urllib.request.Request(url, headers={'Authorization': 'Bearer bootstrap-c'})
with urllib.request.urlopen(request, timeout=5) as response:
    assert response.status == 200 and json.load(response)['dictionary_revision'] == 3
base = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/users/standalone'
payload = {'expected_profile_version': 0, 'input': {'fact': {'field': 'human.length',
    'value': 'compact', 'kind': 'stated_preference'}, 'basis': {'type': 'setting', 'form_id': 'standalone-form'}}}
request = urllib.request.Request(base + '/claims', method='POST', data=json.dumps(payload).encode(),
    headers={'Authorization': 'Bearer bootstrap-c', 'Content-Type': 'application/json',
             'Idempotency-Key': 'standalone-write'})
with urllib.request.urlopen(request, timeout=5) as response:
    receipt = json.load(response)
    assert response.status == 201 and receipt['profile_version'] == 1
cursor, found = None, False
while True:
    url = base + '/claims' + ('?' + urllib.parse.urlencode({'cursor': cursor}) if cursor else '')
    request = urllib.request.Request(url, headers={'Authorization': 'Bearer bootstrap-c'})
    with urllib.request.urlopen(request, timeout=5) as response:
        page = json.load(response)
    found |= any(item['fact']['field'] == 'human.length' and item['fact']['value'] == 'compact'
                 for item in page['items'])
    cursor = page['next_cursor']
    if not cursor:
        break
assert found
now = datetime.now(timezone.utc).isoformat()
view = {'read_id': 'standalone-view', 'scope': {'tenant': 'studio', 'user': 'standalone', 'persona': 'mira',
    'relation': 'relation-c', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
    'as_of': now, 'known_at': now, 'mode': 'live'}
request = urllib.request.Request(base + '/views', method='POST', data=json.dumps(view).encode(),
    headers={'Authorization': 'Bearer bootstrap-c', 'Content-Type': 'application/json'})
with urllib.request.urlopen(request, timeout=5) as response:
    projection = json.load(response)
assert response.status == 200 and [(item['field'], item['value']) for item in projection['features']] == [('human.length', 'compact')]
def initiative(read_id):
    current = datetime.now(timezone.utc).isoformat()
    body = view | {'read_id': read_id, 'purpose': 'initiative', 'as_of': current, 'known_at': current}
    request = urllib.request.Request(base + '/views', method='POST', data=json.dumps(body).encode(),
        headers={'Authorization': 'Bearer bootstrap-c', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        return body, json.load(response)
def mention(version, revision, value):
    body = {'action': 'set_mention', 'expected_profile_version': version,
            'expected_revision': revision, 'initiative': value}
    request = urllib.request.Request(base + '/claims/' + receipt['claim_id'] + '/changes', method='POST',
        data=json.dumps(body).encode(), headers={'Authorization': 'Bearer bootstrap-c',
        'Content-Type': 'application/json', 'Idempotency-Key': 'standalone-' + value})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)
_, denied = initiative('initiative-default-deny')
assert denied['features'] == []
assert mention(1, 1, 'allow')['profile_version'] == 2
allowed_body, allowed = initiative('initiative-allow')
assert [(item['field'], item['use']) for item in allowed['features']] == [('human.length', 'may_ask')]
assert mention(2, 2, 'deny')['profile_version'] == 3
try:
    request = urllib.request.Request(base + '/views', method='POST',
        data=json.dumps(allowed_body | {'profile_snapshot': allowed['profile_snapshot']}).encode(),
        headers={'Authorization': 'Bearer bootstrap-c', 'Content-Type': 'application/json'})
    urllib.request.urlopen(request, timeout=5)
except urllib.error.HTTPError as error:
    assert error.code == 409
else:
    raise AssertionError('initiative snapshot survived revocation')
_, denied_again = initiative('initiative-revoked')
assert denied_again['features'] == []
print('Compose User Profile: standalone HTTP read/write with other services stopped: OK')
PY

# Verify each owner separately, retaining PostgreSQL but no other service.
compose stop user-profile user-profile-housekeeping profile-confirmation-recovery
compose up -d --no-deps --wait --wait-timeout 90 memory
python3 "$root/services/common/tests/check_standalone_services_network.py" memory
compose stop memory
compose up -d --no-deps --wait --wait-timeout 90 agent-profile
python3 "$root/services/common/tests/check_standalone_services_network.py" agent
