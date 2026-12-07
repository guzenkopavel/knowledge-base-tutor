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
compose exec -T memory python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T user-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose run --pull never --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/seed_bootstrap.py"
python3 "$root/services/common/tests/check_bootstrap_persona_flow.py"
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
