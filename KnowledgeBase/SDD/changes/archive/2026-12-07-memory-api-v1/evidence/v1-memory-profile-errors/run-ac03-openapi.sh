#!/bin/sh
set -eu
root=/Users/pavel/.codex/worktrees/f739/knowledge-base-tutor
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
CONTRACT_ROOT="$root" uv run --offline --with PyYAML --with "jsonschema[format]" --with referencing python "$root/KnowledgeBase/SDD/changes/memory-api-v1/evidence/v1-independent-outage/openapi-live-driver.py" "$root/services/common/tests/check_ac03_compose.py" prepare "$lockdir/ac03.json"
compose restart memory
compose up --no-build --pull never -d --wait --wait-timeout 180 memory
CONTRACT_ROOT="$root" uv run --offline --with PyYAML --with "jsonschema[format]" --with referencing python "$root/KnowledgeBase/SDD/changes/memory-api-v1/evidence/v1-independent-outage/openapi-live-driver.py" "$root/services/common/tests/check_ac03_compose.py" verify "$lockdir/ac03.json"
printf "%s\n" "Targeted AC-03 OpenAPI validation completed"
