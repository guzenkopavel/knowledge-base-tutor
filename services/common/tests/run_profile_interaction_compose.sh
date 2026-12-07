#!/bin/sh
# Isolated network check for typed interaction inputs; no engine/model calls.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-interaction-$$"
routes=$(mktemp)
encoder_log=$(mktemp)
encoder_pid=''
lockdir=''
clock_override=$(mktemp)
printf 'services: {}\n' > "$clock_override"
if [ "${CONTROL_OCCURRENCE_CLOCK:-0}" = 1 ]; then
  cat > "$clock_override" <<'EOF'
services:
  memory:
    environment:
      PGOPTIONS: "-c search_path=walkthrough_clock,pg_catalog,public"
  user-profile:
    environment:
      PGOPTIONS: "-c search_path=walkthrough_clock,pg_catalog,public"
EOF
fi
printf '%s\n' '{"occurrence-profile-net":{"studio":"occurrence-profile-net"},"multiapp-a":{"studio":"multiapp-a"},"multiapp-b":{"studio":"multiapp-b"},"tenant-boundary-net":{"north":"tenant-boundary-north","south":"tenant-boundary-south"}}' > "$routes"
export MEMORY_PROFILE_ROUTES_FILE="$routes"
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export COMPACT_LLM_URL=http://127.0.0.1:19009/v1/chat/completions COMPACT_LLM_MODEL=test COMPACT_LLM_API_KEY=test
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
embedding_port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
export MEMORY_EMBEDDINGS_URL="http://host.docker.internal:$embedding_port/v1/embeddings"
export MEMORY_EMBEDDINGS_KEY=disposable-embedding-token PILOT_GATEWAY_TOKEN=disposable-embedding-token
export OPENROUTER_API_KEY=unused
set -- $(python3 -c 'import socket; ss=[socket.socket() for _ in range(3)]; [s.bind(("127.0.0.1",0)) for s in ss]; print(*[s.getsockname()[1] for s in ss]); [s.close() for s in ss]')
export MEMORY_PORT="$1" USER_PROFILE_PORT="$2" AGENT_PROFILE_PORT="$3"
compose() {
  if [ -n "$lockdir" ]; then
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$clock_override" -f "$lockdir/images.json" -p "$project" "$@"
  else
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$clock_override" -p "$project" "$@"
  fi
}
cleanup() { compose --profile embedding-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; if [ -n "$encoder_pid" ]; then kill "$encoder_pid" 2>/dev/null || true; wait "$encoder_pid" 2>/dev/null || true; fi; rm -f "$routes" "$encoder_log" "$clock_override"; if [ -n "$lockdir" ]; then rm -rf "$lockdir"; fi; }
trap cleanup EXIT HUP INT TERM
if [ "${LOCKED_IMAGES:-0}" = 1 ]; then
  lockdir=$(mktemp -d)
  python3 "$root/deploy/lock-images.py" "$lockdir/images.json"
  python3 "$root/deploy/lock-images.py" --verify "$lockdir/images.json"
  if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
    python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$lockdir/images.json" \
      --service postgres --service memory --service user-profile --service agent-profile --service memory-embedding-worker
  fi
  python3 - "$lockdir/images.json" <<'PY'
import json,sys
lock=json.load(open(sys.argv[1]))
print('Image lock IDs:',json.dumps(lock['services'],sort_keys=True),flush=True)
PY
fi
if [ -n "${RELEASE_IMAGE_LOCK:-}" ] && [ -z "$lockdir" ]; then
  echo "RELEASE_IMAGE_LOCK requires LOCKED_IMAGES=1" >&2; exit 1
fi
uv run --offline --script "$root/KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py" --port "$embedding_port" > "$encoder_log" 2>&1 &
encoder_pid=$!
python3 - "$embedding_port" <<'PY'
import json, os, sys, time, urllib.error, urllib.request
url = 'http://127.0.0.1:' + sys.argv[1] + '/v1/embeddings'
deadline = time.monotonic() + 180
while time.monotonic() < deadline:
    request = urllib.request.Request(url, data=json.dumps({'input':['проверка готовности']}).encode(),
        headers={'Authorization':'Bearer ' + os.environ['PILOT_GATEWAY_TOKEN'],
                 'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=min(10, max(0.1, deadline-time.monotonic()))) as response:
            data = json.load(response)
        vector = data['data'][0]['embedding']
        if len(vector) != 384 or any(type(value) not in (int,float) for value in vector):
            raise ValueError('unexpected embedding dimensions or values')
        print('Local MiniLM provider returned a 384-dimensional readiness embedding', flush=True)
        break
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        time.sleep(1)
else:
    raise RuntimeError('local encoder did not return a valid embedding within 180 seconds')
PY
if [ -n "$lockdir" ]; then
  compose up -d --no-build --pull never --wait --wait-timeout 180 memory user-profile agent-profile
  compose --profile embedding-worker up -d --no-build --pull never memory-embedding-worker
  for service in memory user-profile agent-profile memory-embedding-worker; do
    container=$(compose ps -q "$service")
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lockdir/images.json" "$service")
    actual=$(docker inspect -f '{{.Image}}' "$container")
    test "$actual" = "$expected"
  done
else
  compose up -d --build --wait --wait-timeout 180 memory user-profile agent-profile
  compose --profile embedding-worker up -d memory-embedding-worker
fi
compose exec -T memory python - < "$root/services/common/tests/seed_bootstrap.py"
compose cp "$root/services/common/tests/fake_compact_server.py" memory:/tmp/fake_compact_server.py
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not start')"
compose exec -e AC01_REQUIRE_EMBEDDING=1 -T memory python - < "$root/services/common/tests/check_ac01_compose.py"
compose exec -T user-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_two_tenant_memory_compose.py"
compose exec -T memory python - < "$root/services/common/tests/check_two_tenant_memory_compose.py"
compose run --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/seed_bootstrap.py"
python3 "$root/services/common/tests/check_profile_interaction_http.py"
compose exec -T memory python - memory < "$root/services/common/tests/check_multiapp_erasure_compose.py"
compose exec -T user-profile python - profile < "$root/services/common/tests/check_multiapp_erasure_compose.py"
compose run --rm --no-deps -T migrate-agent-profile python - agent < "$root/services/common/tests/check_multiapp_erasure_compose.py"
multiapp=$(compose exec -T memory python - run < "$root/services/common/tests/check_multiapp_erasure_compose.py")
printf '%s\n' "$multiapp"
case "$multiapp" in
  *'Partial AC-15: two apps, semantic isolation, profile erasure and persona retirement: OK'*) ;;
  *) echo 'Multi-application erasure scenario did not finish' >&2; exit 1 ;;
esac
occurrence_result=$(compose exec -T memory python - < "$root/services/common/tests/check_occurrence_compose.py")
printf '%s\n' "$occurrence_result"
case "$occurrence_result" in
  *'Partial AC-05 HTTP: concurrent claim, two applications, source revocation and delivered receipt: OK'*) ;;
  *) echo 'Occurrence HTTP scenario did not finish' >&2; exit 1 ;;
esac
case "$occurrence_result" in
  *'Partial AC-05 HTTP: policy pause, moved schedule and late channel receipt: OK'*) ;;
  *) echo 'Occurrence policy and move scenario did not finish' >&2; exit 1 ;;
esac
case "$occurrence_result" in
  *'Partial AC-05 HTTP: unknown outcome blocks redispatch until receipt: OK'*) ;;
  *) echo 'Occurrence unknown outcome scenario did not finish' >&2; exit 1 ;;
esac
case "$occurrence_result" in
  *'Partial AC-05 HTTP: revocation between poll and claim and application isolation: OK'*) ;;
  *) echo 'Occurrence revocation before claim scenario did not finish' >&2; exit 1 ;;
esac
compose exec -T user-profile python - profile < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - < "$root/services/common/tests/check_profile_dictionary_pages_compose.py"
compose exec -T -e CONTROL_OCCURRENCE_CLOCK="${CONTROL_OCCURRENCE_CLOCK:-0}" memory python - prepare < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - revoke < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - denied-before-claim < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - restore < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - claim < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - revoke < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T memory python - denied < "$root/services/common/tests/check_occurrence_profile_compose.py"
compose exec -T user-profile python - restore < "$root/services/common/tests/check_occurrence_profile_compose.py"
result=$(compose exec -T memory python - check < "$root/services/common/tests/check_occurrence_profile_compose.py")
printf '%s\n' "$result"
case "$result" in
  *'Partial AC-05: real HTTP profile initiative revocation closes claim, preserves receipt: OK'*) ;;
  *) echo 'Occurrence profile revocation scenario did not finish' >&2; exit 1 ;;
esac
