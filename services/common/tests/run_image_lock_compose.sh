#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
: "${PYTHON:=/tmp/companion-implementation-venv/bin/python}"
if ! "$PYTHON" -c 'import fastapi, httpx, psycopg, requests, yaml' >/dev/null 2>&1; then
  echo "Acceptance Python dependencies missing; install services/common/tests/requirements.txt into $PYTHON" >&2
  exit 1
fi
project="companion-lock-test-$$"
lockdir=$(mktemp -d)
lock="$lockdir/images.json"
export MEMORY_GATEWAY_ROUTES_FILE="$lockdir/gateway.json"
export PROFILE_MEMORY_ROUTES_FILE="$lockdir/profile-memory.json"
export MEMORY_PROFILE_ROUTES_FILE="$lockdir/memory-profile.json"
export MEMORY_GATEWAY_HASH_KEY=disposable-compose-gateway-hmac-key-32-bytes
export COMPACT_LLM_URL=http://127.0.0.1:19009/v1/chat/completions COMPACT_LLM_MODEL=test COMPACT_LLM_API_KEY=test
printf '%s\n' '{"ac02-compose":{"studio":{"chat":{"url":"http://127.0.0.1:19011/chat","token":"test","model":"test"}}}}' > "$MEMORY_GATEWAY_ROUTES_FILE"
printf '%s\n' '{"delegation-net":{"studio":"delegation-net-token"},"notice-net":{"studio":"notice-net-profile"},"pause-a":{"studio":"pause-a-notifier"},"pause-b":{"studio":"pause-b-notifier"},"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"}}' > "$PROFILE_MEMORY_ROUTES_FILE"
printf '%s\n' '{"delegation-net":{"studio":"delegation-net-token"},"notice-net":{"studio":"notice-net-memory"},"multiapp-a":{"studio":"multiapp-a"},"multiapp-b":{"studio":"multiapp-b"},"occurrence-profile-net":{"studio":"occurrence-profile-net"},"pause-a":{"studio":"pause-a"},"pause-b":{"studio":"pause-b"},"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"},"tenant-boundary-net":{"north":"tenant-boundary-north","south":"tenant-boundary-south"}}' > "$MEMORY_PROFILE_ROUTES_FILE"
cat > "$lockdir/profile-proxy.yaml" <<'EOF'
services:
  postgres:
    ports: ["127.0.0.1::5432"]
  memory:
    environment:
      USER_PROFILE_API_URL: http://127.0.0.1:19010
      PGOPTIONS: "-c search_path=walkthrough_clock,pg_catalog,public"
  memory-profile-extraction-worker:
    environment:
      HINDSIGHT_API_URL: http://127.0.0.1:19012
  user-profile:
    environment:
      PGOPTIONS: "-c search_path=walkthrough_clock,pg_catalog,public"
EOF
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:19999/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
embedding_port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
export MEMORY_EMBEDDINGS_URL="http://host.docker.internal:$embedding_port/v1/embeddings"
export MEMORY_EMBEDDINGS_KEY=disposable-embedding-token PILOT_GATEWAY_TOKEN=disposable-embedding-token
export OPENROUTER_API_KEY=unused
export MEMOBASE_CONTROL_DATABASE_URL=postgresql://companion_memobase_control:test-control@postgres:5432/companion_memobase_control
export MEMOBASE_CONTROL_REDIS_URL=redis://127.0.0.1:1 MEMOBASE_LLM_API_KEY=test
export MEMOBASE_LLM_BASE_URL=http://127.0.0.1:19011/v1 MEMOBASE_BEST_LLM_MODEL=test MEMOBASE_SUMMARY_LLM_MODEL=test
encoder_pid=''
set -- $(python3 -c 'import socket; ss=[socket.socket() for _ in range(3)]; [s.bind(("127.0.0.1",0)) for s in ss]; print(*[s.getsockname()[1] for s in ss]); [s.close() for s in ss]')
export MEMORY_PORT="$1" USER_PROFILE_PORT="$2" AGENT_PROFILE_PORT="$3"
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$root/deploy/compose.memobase-control.yaml" -f "$lockdir/profile-proxy.yaml" -f "$lock" -p "$project" "$@"; }
cleanup() { result=$?; if [ "$result" -ne 0 ]; then worker=$(compose ps -aq memory-embedding-worker 2>/dev/null || true); if [ -n "$worker" ]; then docker inspect -f 'Embedding worker at failure: state={{.State.Status}} running={{.State.Running}} exit={{.State.ExitCode}} restarts={{.RestartCount}}' "$worker" >&2 || true; docker top "$worker" >&2 || true; fi; compose exec -T postgres psql -U postgres -d postgres -c "SELECT pid,datname,state,wait_event_type,wait_event,pg_blocking_pids(pid),left(query,160) AS query FROM pg_stat_activity WHERE datname LIKE 'companion_%' AND (state <> 'idle' OR cardinality(pg_blocking_pids(pid)) > 0) ORDER BY pid" >&2 || true; compose logs --tail 80 memory user-profile memory-embedding-worker hindsight >&2 || true; fi; compose --profile embedding-worker --profile profile-extraction --profile profile-notifier --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; docker rm -f "$project-image-anchor" >/dev/null 2>&1 || true; if [ -n "$encoder_pid" ]; then kill "$encoder_pid" 2>/dev/null || true; wait "$encoder_pid" 2>/dev/null || true; fi; rm -rf "$lockdir"; }
trap cleanup EXIT HUP INT TERM
lock_images() { python3 deploy/lock-images.py --compose-file "$root/compose.yaml" --compose-file "$root/deploy/compose.memobase-control.yaml" --compose-file "$lockdir/profile-proxy.yaml" "$@"; }
lock_images "$lock"
lock_images --verify "$lock"
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$lock"
fi
if [ -n "${RELEASE_IMAGE_LOCK_OUT:-}" ]; then
  python3 - "$lock" "$RELEASE_IMAGE_LOCK_OUT" <<'PY'
from pathlib import Path
import sys
with Path(sys.argv[2]).open('x', encoding='utf-8') as target:
    target.write(Path(sys.argv[1]).read_text(encoding='utf-8'))
PY
fi
# The optional control worker is recreated after the transfer scenario; keep
# its fixed image referenced even when that scenario removes Compose orphans.
control_image=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"]["memory-profile-extraction-worker"]["image"])' "$lock")
docker create --name "$project-image-anchor" "$control_image" true >/dev/null
test "$(docker inspect -f '{{.Image}}' "$project-image-anchor")" = "$control_image"
if lock_images "$lock" > /dev/null 2>&1; then
  echo 'Existing image lock was unexpectedly overwritten' >&2; exit 1
fi
python3 - "$lock" <<'PY'
import json,sys
lock=json.load(open(sys.argv[1]))
assert len(lock['services']) >= 18
assert all(set(v)=={'image'} and v['image'].startswith('sha256:') for v in lock['services'].values())
assert 'test-hindsight' not in json.dumps(lock)
print('Image lock IDs:',json.dumps(lock['services'],sort_keys=True))
PY
python3 - "$lock" "$lockdir/incomplete.json" <<'PY'
import json,sys
lock=json.load(open(sys.argv[1]))
del lock['services']['memory']
with open(sys.argv[2], 'w') as output:
 json.dump(lock, output)
PY
if lock_images --verify "$lockdir/incomplete.json" >/dev/null 2>&1; then
  echo 'Incomplete image lock was unexpectedly accepted' >&2; exit 1
fi
python3 - "$lock" "$lockdir/missing.json" <<'PY'
import json,sys
lock=json.load(open(sys.argv[1]))
lock['services']['memory']['image']='sha256:'+'0'*64
with open(sys.argv[2], 'w') as output:
 json.dump(lock, output)
PY
if lock_images --verify "$lockdir/missing.json" >/dev/null 2>&1; then
  echo 'Missing locked image was unexpectedly accepted' >&2; exit 1
fi
compose up --no-build --pull never -d --wait --wait-timeout 180
for service in postgres hindsight memory user-profile agent-profile memory-housekeeping user-profile-housekeeping; do
 container=$(compose ps -q "$service")
 test -n "$container"
 expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lock" "$service")
 actual=$(docker inspect -f '{{.Image}}' "$container")
 test "$actual" = "$expected"
done
compose exec -T memory python - < "$root/services/common/tests/seed_bootstrap.py"
compose cp "$root/services/common/tests/fake_compact_server.py" memory:/tmp/fake_compact_server.py
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not start')"
compose exec -T memory python - < "$root/services/common/tests/check_ac01_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_unbound_time_compose.py"
compose cp "$root/services/common/tests/fake_gateway_server.py" memory:/tmp/fake_gateway_server.py
compose exec -d -T memory python /tmp/fake_gateway_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19011),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake gateway server did not start')"
compose exec -T memory python - < "$root/services/common/tests/check_ac02_compose.py"
python3 "$root/services/common/tests/check_compact_late_delivery.py"
python3 "$root/services/common/tests/check_ac03_compose.py" prepare "$lockdir/ac03.json"
compose restart memory
compose up --no-build --pull never -d --wait --wait-timeout 180 memory
python3 "$root/services/common/tests/check_ac03_compose.py" verify "$lockdir/ac03.json"
compose exec -T memory python - memory < "$root/services/common/tests/check_compose_profile_delegation.py"
compose exec -T user-profile python - user-profile < "$root/services/common/tests/check_compose_profile_delegation.py"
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
print('Compose AC-09: one owner claim and receipt after lost response: OK')
PY
compose stop memory
compose exec -T user-profile python - <<'PY'
from datetime import datetime, timezone
import requests
instant=datetime.now(timezone.utc).isoformat()
body={'read_id':'dependency-down','scope':{'tenant':'studio','user':'u','persona':'p',
      'relation':'r','channel':'web','audience':'private','scene':None,'branch':'main'},
      'as_of':instant,'known_at':instant,'mode':'live','purpose':'direct_answer'}
response=requests.post('http://127.0.0.1:8000/v1/users/u/views',json=body,
    headers={'Authorization':'Bearer delegation-net-token'},timeout=30)
assert response.status_code==503 and 'виолончель' not in response.text,(response.status_code,response.text)
print('Compose AC-09: missing mandatory Memory evidence fails closed: OK')
PY
compose up --no-build --pull never -d --no-deps --wait --wait-timeout 180 memory
compose cp "$root/services/common/tests/compose_drop_profile_response.py" memory:/tmp/compose_drop_profile_response.py
compose exec -d -e PROFILE_PROXY_DROP=0 -T memory python /tmp/compose_drop_profile_response.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19010),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('profile response proxy did not restart')"
compose exec -T memory python - independent < "$root/services/common/tests/check_compose_profile_delegation.py"
compose exec -T user-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose run --pull never --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/seed_bootstrap.py"
python3 "$root/services/common/tests/check_profile_interaction_http.py"
python3 "$root/services/common/tests/check_bootstrap_scopes.py" before
python3 "$root/services/common/tests/check_bootstrap_memory_flow.py"
python3 "$root/services/common/tests/check_bootstrap_profile_flow.py"
python3 "$root/services/common/tests/check_bootstrap_profile_pages.py" before "$lockdir/profile-pages.json"
snapshot_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["expiry"]["profile_snapshot"])' "$lockdir/profile-pages.json")
compose exec -T -e SNAPSHOT_ID="$snapshot_id" user-profile python - <<'PY'
import os
import psycopg
with psycopg.connect() as db:
    rows = db.execute("UPDATE user_profile_projection_snapshots SET expires_at=clock_timestamp()-interval '1 second' WHERE snapshot_id=%s AND app_id='c' AND read_id='network-expiry'", (os.environ['SNAPSHOT_ID'],)).rowcount
    assert rows == 1, rows
PY
python3 "$root/services/common/tests/check_bootstrap_profile_pages.py" expired "$lockdir/profile-pages.json"
compose exec -T user-profile python - <<'PY'
import psycopg
from services.user_profile.publish_dictionary import publish_dictionary
with psycopg.connect() as db:
    fields = db.execute("SELECT fields FROM profile_dictionary_revisions WHERE app_id='c' AND is_current").fetchone()[0]
    fields = [field | {'allowed_values': ['другая-тема']} if field['field'] == 'human.interest' else field for field in fields]
    assert publish_dictionary(db, {'app_id': 'c', 'expected_revision': 2, 'fields': fields}) == 3
PY
python3 "$root/services/common/tests/check_bootstrap_profile_pages.py" after "$lockdir/profile-pages.json"
compose exec -T user-profile python - < "$root/services/common/tests/check_profile_dictionary_pages_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_occurrence_compose.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T -e CONTROL_OCCURRENCE_CLOCK=1 memory python - prepare < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - revoke < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - denied-before-claim < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - restore < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - claim < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - revoke < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - denied < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - restore < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T -e CONTROL_OCCURRENCE_CLOCK=1 memory python - check < "$root/services/common/tests/check_occurrence_profile_compose.py"
python3 "$root/services/common/tests/check_bootstrap_persona_flow.py"
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js sql b
compose run --pull never --rm --no-deps -T prepare-agent-profile
compose restart agent-profile
compose up --no-build --pull never -d --no-deps --wait --wait-timeout 180 agent-profile
compose exec -T agent-profile node -e "const {Client}=require('./services/agent-profile/node_modules/pg'); (async()=>{const c=new Client(); await c.connect(); const r=await c.query(\"SELECT app_id,adapter FROM agent_profile_app_adapters WHERE app_id IN ('a','b') ORDER BY app_id\"); await c.end(); if(JSON.stringify(r.rows)!==JSON.stringify([{app_id:'a',adapter:'payload'},{app_id:'b',adapter:'sql'}])) process.exit(1)})().catch(()=>process.exit(1))"
python3 "$root/services/common/tests/check_bootstrap_persona_cutover.py"
actual=$(docker inspect -f '{{.Image}}' "$(compose ps -q agent-profile)")
expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"]["agent-profile"]["image"])' "$lock")
test "$actual" = "$expected"
printf '%s\n' 'Compose agent adapter: scoped switch and restart on locked image: OK'
NOTICE_UP_FLAGS='--no-build --pull never'
. "$root/services/common/tests/check_notice_workers_compose.sh"
for service in profile-notice-worker memory-profile-notice-worker; do
  container=$(compose ps --all -q "$service")
  test -n "$container"
  expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lock" "$service")
  actual=$(docker inspect -f '{{.Image}}' "$container")
  test "$actual" = "$expected"
done
python3 "$root/services/common/tests/measure_memory_http.py"
uv run --offline --script "$root/KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py" --port "$embedding_port" > "$lockdir/encoder.log" 2>&1 &
encoder_pid=$!
python3 - "$embedding_port" <<'PY'
import socket,sys,time
for _ in range(120):
 try:
  with socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=.5): break
 except OSError: time.sleep(1)
else: raise RuntimeError('local encoder did not start')
PY
compose --profile embedding-worker up -d --no-build --pull never memory-embedding-worker
container=$(compose ps -q memory-embedding-worker)
expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"]["memory-embedding-worker"]["image"])' "$lock")
test "$(docker inspect -f '{{.Image}}' "$container")" = "$expected"
compose exec -T memory python - memory < "$root/services/common/tests/check_multiapp_erasure_compose.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_multiapp_erasure_compose.py"
compose run --pull never --rm --no-deps -T migrate-agent-profile python - agent < "$root/services/common/tests/check_multiapp_erasure_compose.py"
compose exec -T memory python - run < "$root/services/common/tests/check_multiapp_erasure_compose.py"
export CUTOVER_APP_A=copy-a CUTOVER_APP_B=copy-b
export CUTOVER_SNAPSHOT_DIR="$lockdir"
compose run --pull never --rm --no-deps -T migrate-agent-profile python - <<'PY'
import hashlib
import psycopg
from services.common.register import register
from services.common.register_subject import register_subject
with psycopg.connect() as db:
    for app in ('copy-a', 'copy-b'):
        register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
            'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                'permissions': ['persona.author', 'persona.publish_tenant', 'persona.read', 'persona.customize'],
                'tenants': ['studio']}})
        register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
PY
python3 "$root/services/common/tests/check_shared_cutover_agent.py" seed
python3 "$root/services/common/tests/check_shared_cutover_agent.py" snapshot
python3 "$root/services/common/tests/check_shared_cutover_agent.py" retire
python3 "$root/services/common/tests/check_shared_cutover_agent.py" check
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js sql copy-a
compose exec -T agent-profile node -e "const {Client}=require('./services/agent-profile/node_modules/pg'); (async()=>{const c=new Client(); await c.connect(); const r=await c.query(\"SELECT app_id,adapter FROM agent_profile_app_adapters WHERE app_id IN ('copy-a','copy-b') ORDER BY app_id\"); await c.end(); if(JSON.stringify(r.rows)!==JSON.stringify([{app_id:'copy-a',adapter:'sql'},{app_id:'copy-b',adapter:'payload'}])) process.exit(1)})().catch(()=>process.exit(1))"
python3 "$root/services/common/tests/check_shared_cutover_agent.py" check
compose exec -T -e CUTOVER_APP_A -e CUTOVER_APP_B memory python - < "$root/services/common/tests/check_embedding_cutover_same_install.py"
source_port=$(compose port postgres 5432 | sed 's/.*://')
PROFILE_TEST_IMAGE=$(docker inspect -f '{{.Image}}' "$(compose ps -q user-profile)")
PROFILE_TEST_NETWORK="${project}_default"
export PROFILE_TEST_IMAGE PROFILE_TEST_NETWORK
export PROFILE_TEST_COMPOSE_PROJECT="$project" PROFILE_TEST_COMPOSE_ROOT="$root" PROFILE_TEST_COMPOSE_LOCKDIR="$lockdir"
# The standalone profile test covers deliberately unresolved timestamps; in
# this shared installation keep the real housekeeping process running.
TEST_IMAGE="$(docker inspect -f '{{.Image}}' "$(compose ps -q postgres)")" \
PROFILE_TEST_SHARED_HOUSEKEEPING=1 PROFILE_TEST_SOURCE_PORT="$source_port" PYTHON="${PROFILE_TRANSFER_PYTHON:-$PYTHON}" \
    sh "$root/services/common/tests/run_profile_transfer_integration.sh" \
    services.common.tests.test_profile_transfer_copy_integration.ProfileTransferCopyTest.test_closed_app_copies_to_empty_store_with_portable_history
# Return the installation to its original single-store configuration before
# the temporary target database is removed and subsequent scenarios begin.
compose up --no-build --pull never -d --no-deps --wait --wait-timeout 180 \
    user-profile user-profile-housekeeping profile-confirmation-recovery profile-notice-worker
compose stop profile-notice-worker
compose exec -T memory python - < "$root/services/common/tests/check_shared_cutover_memory_after_profile.py"
python3 "$root/services/common/tests/check_shared_cutover_agent.py" check
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js payload copy-a
compose exec -T memory python - < "$root/services/common/tests/check_shared_cutover_memory_after_profile.py"
python3 "$root/services/common/tests/check_shared_cutover_agent.py" check
printf '%s\n' 'Shared applications: Agent and Memory cutovers and rollback preserve scoped data: OK'
# Keep Agent Profile on its alternate adapter through Memory's index switch
# and rollback, then verify the pinned variant before and after its own rollback.
python3 "$root/services/common/tests/check_bootstrap_persona_cutover.py"
compose exec -T agent-profile node services/agent-profile/dist/switch-adapter.js payload b
python3 "$root/services/common/tests/check_bootstrap_persona_cutover.py"
printf '%s\n' 'Compose agent and Memory adapters: overlapping switches and Agent rollback: OK'
compose exec -T -e MEMOBASE_CONTROL_DB_PASSWORD=test-control postgres sh -s < "$root/deploy/postgres/provision-memobase-control.sh" >/dev/null
compose --profile profile-extraction up -d --no-build --pull never --wait --wait-timeout 180 memory-profile-extraction-worker
compose cp "$root/services/common/tests/fake_memobase_model.py" memory-profile-extraction-worker:/tmp/fake_memobase_model.py
compose exec -d -T memory-profile-extraction-worker python /tmp/fake_memobase_model.py
compose cp "$root/services/common/tests/fake_profile_reflect.py" memory-profile-extraction-worker:/tmp/fake_profile_reflect.py
compose exec -d -T memory-profile-extraction-worker python /tmp/fake_profile_reflect.py
compose exec -T memory-profile-extraction-worker python -c "import socket,time
for port in (19011,19012):
 for i in range(100):
  try: socket.create_connection(('127.0.0.1',port),timeout=1).close(); break
  except OSError: time.sleep(.1)
 else: raise SystemExit('controlled extraction server did not start')"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_extraction_compose.py"
compose run --pull never --rm --no-deps -T migrate-hindsight-fence
compose cp "$root/services/common/tests/forward_hindsight_embeddings.py" hindsight:/tmp/forward_hindsight_embeddings.py
compose exec -d -T -e TEST_EMBEDDING_URL="$MEMORY_EMBEDDINGS_URL" -e TEST_EMBEDDING_TOKEN="$MEMORY_EMBEDDINGS_KEY" hindsight python /tmp/forward_hindsight_embeddings.py
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - memory < "$root/services/common/tests/check_extraction_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_extracted_context_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_profile_real_embeddings_compose.py"
container=$(compose ps -q memory-embedding-worker)
if [ -z "$container" ]; then
  echo 'Embedding worker container is absent before index cutover' >&2
  exit 1
fi
docker inspect -f 'Embedding worker before cutover: state={{.State.Status}} running={{.State.Running}} exit={{.State.ExitCode}} restarts={{.RestartCount}} image={{.Image}}' "$container"
test "$(docker inspect -f '{{.State.Running}}' "$container")" = true
expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"]["memory-embedding-worker"]["image"])' "$lock")
test "$(docker inspect -f '{{.Image}}' "$container")" = "$expected"
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not start')"
compose exec -T -e HINDSIGHT_REAL_EMBEDDINGS=1 -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - < "$root/services/common/tests/check_hindsight_vector_cutover.py"
compose run --pull never --rm --no-deps -T migrate-hindsight-fence
compose --profile profile-notifier --profile profile-extraction up -d --no-build --pull never --wait --wait-timeout 180 profile-notice-worker memory-profile-extraction-worker
for service in profile-notice-worker memory-profile-extraction-worker; do
  container=$(compose ps -q "$service")
  expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lock" "$service")
  test "$(docker inspect -f '{{.Image}}' "$container")" = "$expected"
done
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" \
  -e PROFILE_REFLECT_TEST_URL=http://memory-profile-extraction-worker:19012/test/ memory python - \
  < "$root/services/common/tests/check_hindsight_two_app_pause.py"
compose stop memory-profile-extraction-worker profile-notice-worker
pg_port=$(compose port postgres 5432 | sed 's/.*://')
: "${PYTHON:=/tmp/companion-implementation-venv/bin/python}"
TEST_PG_PORT="$pg_port" TEST_MEMORY_HTTP_URL="http://127.0.0.1:$MEMORY_PORT" \
  "$PYTHON" -m unittest services.common.tests.test_time_walkthrough_integration -v
python3 "$root/services/common/tests/check_persona_memory_network.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_two_tenant_memory_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_two_tenant_memory_compose.py"
# AC-11 on this very installation: retain the shared PostgreSQL, but stop
# the other APIs and workers before checking each owner over its public HTTP.
compose --profile embedding-worker --profile profile-extraction --profile profile-notifier --profile engine-worker \
  stop memory memory-housekeeping memory-engine-worker memory-embedding-worker memory-profile-extraction-worker \
  memory-profile-notice-worker profile-notice-worker agent-profile hindsight
python3 "$root/services/common/tests/check_standalone_profile_network.py"
compose stop user-profile user-profile-housekeeping profile-confirmation-recovery
compose up --no-build --pull never -d --no-deps --wait --wait-timeout 180 memory
python3 "$root/services/common/tests/check_standalone_services_network.py" memory
compose stop memory
compose up --no-build --pull never -d --no-deps --wait --wait-timeout 180 agent-profile
python3 "$root/services/common/tests/check_standalone_services_network.py" agent
printf '%s\n' 'All 11 time walkthrough alternatives ran on the same locked three-service installation.'
printf '%s\n' 'Image lock: three APIs and engine start from fixed images without build/pull; two app scopes work: OK'
