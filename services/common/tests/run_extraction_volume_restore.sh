#!/bin/sh
# Restore a queued profile extraction from an isolated cold cluster copy.
set -eu
if [ "${RESTORE_EXTRACTION_FORGET:-0}" = 1 ] && [ "${RESTORE_EXTRACTION_INFLIGHT:-0}" != 1 ]; then
  printf '%s\n' 'RESTORE_EXTRACTION_FORGET requires RESTORE_EXTRACTION_INFLIGHT=1' >&2
  exit 2
fi
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
project="companion-extraction-copy-$$"
volume="$project-restored"
tmp=$(mktemp -d)
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:19999/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export MEMOBASE_CONTROL_DATABASE_URL=postgresql://companion_memobase_control:test-control@postgres:5432/companion_memobase_control
export MEMOBASE_CONTROL_REDIS_URL=redis://127.0.0.1:1 MEMOBASE_LLM_API_KEY=test
export MEMOBASE_LLM_BASE_URL=http://127.0.0.1:19011/v1 MEMOBASE_BEST_LLM_MODEL=test MEMOBASE_SUMMARY_LLM_MODEL=test
export MEMORY_PORT=0 USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
export MEMORY_PROFILE_ROUTES_FILE="$tmp/routes.json" PROFILE_MEMORY_ROUTES_FILE="$tmp/routes.json"
printf '%s\n' '{"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"}}' > "$tmp/routes.json"
printf '%s\n' 'services:' '  memory-profile-extraction-worker:' '    environment:' '      HINDSIGHT_API_URL: http://127.0.0.1:19012' > "$tmp/worker.yaml"
printf 'volumes:\n  companion-postgres:\n    external: true\n    name: %s\n' "$volume" > "$tmp/restore.yaml"
python3 deploy/lock-images.py --compose-file compose.yaml --compose-file deploy/compose.memobase-control.yaml --compose-file "$tmp/worker.yaml" "$tmp/images.json"
python3 deploy/lock-images.py --compose-file compose.yaml --compose-file deploy/compose.memobase-control.yaml --compose-file "$tmp/worker.yaml" --verify "$tmp/images.json"
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  python3 services/common/release_image_lock.py "$RELEASE_IMAGE_LOCK" "$tmp/images.json" --service postgres --service hindsight --service memory --service user-profile --service memory-profile-extraction-worker
fi
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$root/deploy/compose.memobase-control.yaml" -f "$tmp/worker.yaml" -f "$tmp/images.json" -p "$project" "$@"; }
restored() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$root/deploy/compose.memobase-control.yaml" -f "$tmp/worker.yaml" -f "$tmp/restore.yaml" -f "$tmp/images.json" -p "$project" "$@"; }
cleanup() { restored --profile profile-extraction down --volumes --remove-orphans >/dev/null 2>&1 || true; compose --profile profile-extraction down --volumes --remove-orphans >/dev/null 2>&1 || true; docker volume rm "$volume" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT HUP INT TERM
compose up --no-build --pull never -d --wait --wait-timeout 180 postgres
compose exec -T -e MEMOBASE_CONTROL_DB_PASSWORD=test-control postgres sh -s < deploy/postgres/provision-memobase-control.sh >/dev/null
compose --profile profile-extraction up --no-build --pull never -d --wait --wait-timeout 180 memory memory-profile-extraction-worker
compose stop memory-profile-extraction-worker
compose exec -T user-profile python - profile < services/common/tests/check_extraction_compose.py
compose exec -T -e RESTORE_EXTRACTION_PREPARE=1 memory python - memory < services/common/tests/check_extraction_compose.py > "$tmp/state.json"
if [ "${RESTORE_EXTRACTION_INFLIGHT:-0}" = 1 ]; then
  # Hold the job while starting controlled transports; then permit the real
  # worker to claim it and block inside the model call before cold copying.
  compose exec -T -e RESTORE_EXTRACTION_STATE="$(cat "$tmp/state.json")" memory python - <<'PY'
import json, os, psycopg
window=json.loads(os.environ['RESTORE_EXTRACTION_STATE'])['window']
with psycopg.connect('') as db:
    assert db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id=%s AND status='ready'",(window,)).rowcount == 1
PY
  compose --profile profile-extraction up --no-build --pull never -d --no-deps memory-profile-extraction-worker
  compose cp services/common/tests/fake_memobase_model.py memory-profile-extraction-worker:/tmp/fake_memobase_model.py
  compose cp services/common/tests/fake_profile_reflect.py memory-profile-extraction-worker:/tmp/fake_profile_reflect.py
  compose exec -d -T memory-profile-extraction-worker python /tmp/fake_memobase_model.py
  compose exec -d -T memory-profile-extraction-worker python /tmp/fake_profile_reflect.py
  compose exec -T memory-profile-extraction-worker python - <<'PY'
import time, requests
for _ in range(100):
    try:
        requests.post('http://127.0.0.1:19012/test/hold',timeout=1).raise_for_status()
        break
    except requests.RequestException:
        time.sleep(.1)
else:
    raise RuntimeError('controlled reflector did not start')
PY
  compose exec -T -e RESTORE_EXTRACTION_STATE="$(cat "$tmp/state.json")" memory python - <<'PY'
import json, os, psycopg
window=json.loads(os.environ['RESTORE_EXTRACTION_STATE'])['window']
with psycopg.connect('') as db:
    assert db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s AND status='ready'",(window,)).rowcount == 1
PY
  compose exec -T memory-profile-extraction-worker python - <<'PY'
import time, requests
for _ in range(180):
    if requests.get('http://127.0.0.1:19012/test/held',timeout=2).json()['held']:
        print('Extraction entered controlled model call before interruption: OK',flush=True)
        break
    time.sleep(.5)
else:
    raise RuntimeError('extraction did not enter the model call')
PY
  if [ "${RESTORE_EXTRACTION_FORGET:-0}" = 1 ]; then
    compose exec -T -e RESTORE_EXTRACTION_STATE="$(cat "$tmp/state.json")" memory python - <<'PY'
import json, os, psycopg, requests
state=json.loads(os.environ['RESTORE_EXTRACTION_STATE'])
with psycopg.connect('') as db:
    version=db.execute("SELECT version FROM memory_subject_versions WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')",(state['app'],)).fetchone()[0]
r=requests.post('http://127.0.0.1:8000/v1/sessions/'+state['session']+'/commands',
    headers={'Authorization':'Bearer '+state['app'],'Idempotency-Key':'restore-forget'},
    json={'op':'forget','area':'relation','if_version':version,'target':{'source':state['source']}},timeout=30)
r.raise_for_status()
print('Source revoked while extraction call was held: OK',flush=True)
PY
  fi
  compose stop memory-profile-extraction-worker
  # Simulate lease expiration after the crash to keep the test bounded.
  compose exec -T -e RESTORE_EXTRACTION_STATE="$(cat "$tmp/state.json")" memory python - <<'PY'
import json, os, psycopg
window=json.loads(os.environ['RESTORE_EXTRACTION_STATE'])['window']
with psycopg.connect('') as db:
    row=db.execute("SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s",(window,)).fetchone()
    assert row and row[0] in ('extracting','retired'), row
    if row[0] == 'extracting':
        assert db.execute("UPDATE memory_profile_extraction_jobs SET lease_until=clock_timestamp()-interval '1 second',next_attempt=clock_timestamp() WHERE window_id=%s",(window,)).rowcount == 1
PY
fi
compose --profile profile-extraction stop
sh deploy/postgres/volume-copy.sh backup "${project}_companion-postgres" "$tmp/cluster.tar"
docker volume create "$volume" >/dev/null
sh deploy/postgres/volume-copy.sh restore "$volume" "$tmp/cluster.tar"
restored up --no-build --pull never -d --wait --wait-timeout 180 memory user-profile hindsight
restored --profile profile-extraction up --no-build --pull never -d --no-deps memory-profile-extraction-worker
for service in postgres hindsight memory user-profile memory-profile-extraction-worker; do
  container=$(restored ps -q "$service")
  test -n "$container"
  actual=$(docker inspect -f '{{.Image}}' "$container")
  expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$tmp/images.json" "$service")
  test "$actual" = "$expected"
done
printf '%s\n' 'Restored services use the pinned image IDs: OK'
restored cp services/common/tests/fake_memobase_model.py memory-profile-extraction-worker:/tmp/fake_memobase_model.py
restored cp services/common/tests/fake_profile_reflect.py memory-profile-extraction-worker:/tmp/fake_profile_reflect.py
restored exec -d -T memory-profile-extraction-worker python /tmp/fake_memobase_model.py
restored exec -d -T memory-profile-extraction-worker python /tmp/fake_profile_reflect.py
restored exec -T -e RESTORE_EXTRACTION_STATE="$(cat "$tmp/state.json")" -e RESTORE_EXTRACTION_INFLIGHT="${RESTORE_EXTRACTION_INFLIGHT:-0}" -e RESTORE_EXTRACTION_FORGET="${RESTORE_EXTRACTION_FORGET:-0}" memory python - < services/common/tests/check_extraction_volume_restore.py
