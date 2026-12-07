#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
project="companion-lock-test-$$"
lockdir=$(mktemp -d)
lock="$lockdir/images.json"
export MEMORY_GATEWAY_ROUTES_FILE="$lockdir/gateway.json"
export PROFILE_MEMORY_ROUTES_FILE="$lockdir/profile-memory.json"
export MEMORY_PROFILE_ROUTES_FILE="$lockdir/memory-profile.json"
export MEMORY_GATEWAY_HASH_KEY=disposable-compose-gateway-hmac-key-32-bytes
export COMPACT_LLM_URL=http://127.0.0.1:19009/v1/chat/completions COMPACT_LLM_MODEL=test COMPACT_LLM_API_KEY=test
printf '%s\n' '{"ac02-compose":{"studio":{"chat":{"url":"http://127.0.0.1:19011/chat","token":"test","model":"test"}}}}' > "$MEMORY_GATEWAY_ROUTES_FILE"
printf '%s\n' '{"delegation-net":{"studio":"delegation-net-token"},"notice-net":{"studio":"notice-net-profile"},"pause-a":{"studio":"pause-a-notifier"},"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"}}' > "$PROFILE_MEMORY_ROUTES_FILE"
printf '%s\n' '{"delegation-net":{"studio":"delegation-net-token"},"notice-net":{"studio":"notice-net-memory"},"multiapp-a":{"studio":"multiapp-a"},"multiapp-b":{"studio":"multiapp-b"},"occurrence-profile-net":{"studio":"occurrence-profile-net"},"pause-a":{"studio":"pause-a"},"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"},"tenant-boundary-net":{"north":"tenant-boundary-north","south":"tenant-boundary-south"}}' > "$MEMORY_PROFILE_ROUTES_FILE"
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
cleanup() { compose --profile embedding-worker --profile profile-extraction --profile profile-notifier --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; if [ -n "$encoder_pid" ]; then kill "$encoder_pid" 2>/dev/null || true; wait "$encoder_pid" 2>/dev/null || true; fi; rm -rf "$lockdir"; }
trap cleanup EXIT HUP INT TERM
lock_images() { python3 deploy/lock-images.py --compose-file "$root/compose.yaml" --compose-file "$root/deploy/compose.memobase-control.yaml" --compose-file "$lockdir/profile-proxy.yaml" "$@"; }
lock_images "$lock"
lock_images --verify "$lock"
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
    python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$lock"
fi
compose up --no-build --pull never -d --wait --wait-timeout 180
for service in postgres hindsight memory user-profile agent-profile; do
    container=$(compose ps -q "$service")
    test -n "$container"
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lock" "$service")
    actual=$(docker inspect -f '{{.Image}}' "$container")
    test "$actual" = "$expected"
    printf 'Cutover image %s: %s\n' "$service" "$actual"
done
uv run --offline --script "$root/KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py" --port "$embedding_port" > "$lockdir/encoder.log" 2>&1 &
encoder_pid=$!
python3 - "$embedding_port" <<'PY'
import socket,sys,time
for _ in range(100):
    try:
        socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=1).close()
        break
    except OSError:
        time.sleep(.1)
else:
    raise SystemExit('embedding server did not start')
PY
compose --profile embedding-worker up -d --no-build --pull never memory-embedding-worker
container=$(compose ps -q memory-embedding-worker)
test -n "$container"
expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"]["memory-embedding-worker"]["image"])' "$lock")
actual=$(docker inspect -f '{{.Image}}' "$container")
test "$actual" = "$expected"
printf 'Cutover image memory-embedding-worker: %s\n' "$actual"
compose cp "$root/services/common/tests/fake_compact_server.py" memory:/tmp/fake_compact_server.py
compose exec -d -T memory python /tmp/fake_compact_server.py
compose exec -T memory python -c "import socket,time
for i in range(50):
 try:
  socket.create_connection(('127.0.0.1',19009),timeout=1).close(); break
 except OSError: time.sleep(.1)
else: raise SystemExit('fake compact server did not start')"
compose run --pull never --rm --no-deps -T migrate-hindsight-fence
compose cp "$root/services/common/tests/forward_hindsight_embeddings.py" hindsight:/tmp/forward_hindsight_embeddings.py
compose exec -d -T -e TEST_EMBEDDING_URL="$MEMORY_EMBEDDINGS_URL" -e TEST_EMBEDDING_TOKEN="$MEMORY_EMBEDDINGS_KEY" hindsight python /tmp/forward_hindsight_embeddings.py
compose exec -T -e HINDSIGHT_REAL_EMBEDDINGS=1 -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - < "$root/services/common/tests/check_hindsight_vector_cutover.py"
