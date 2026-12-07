#!/bin/sh
# Disposable locked-image Memory HTTP walkthrough with a test-only DB clock.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-time-$$"
testdir=$(mktemp -d)
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export MEMORY_PORT=0 USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
cat > "$testdir/clock.yaml" <<'EOF'
services:
  postgres:
    ports: ["127.0.0.1::5432"]
  memory:
    environment:
      PGOPTIONS: "-c search_path=walkthrough_clock,pg_catalog,public"
EOF
python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$testdir/clock.yaml" "$testdir/images.json"
python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$testdir/clock.yaml" --verify "$testdir/images.json"
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$testdir/clock.yaml" -f "$testdir/images.json" -p "$project" "$@"; }
cleanup() { compose down --volumes --remove-orphans >/dev/null 2>&1 || true; rm -rf "$testdir"; }
trap cleanup EXIT HUP INT TERM
compose up -d --no-build --pull never --wait --wait-timeout 180 memory
for service in postgres memory; do
  container=$(compose ps -q "$service")
  expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$testdir/images.json" "$service")
  test "$(docker inspect -f '{{.Image}}' "$container")" = "$expected"
  printf 'Verified image %s: %s\n' "$service" "$expected"
done
pg_port=$(compose port postgres 5432 | sed 's/.*://')
http_port=$(compose port memory 8000 | sed 's/.*://')
cd "$root"
: "${PYTHON:=/tmp/companion-implementation-venv/bin/python}"
TEST_PG_PORT="$pg_port" TEST_MEMORY_HTTP_URL="http://127.0.0.1:$http_port" \
  "$PYTHON" -m unittest services.common.tests.test_time_walkthrough_integration -v
printf '%s\n' 'All 11 time walkthrough alternatives executed over HTTP on locked Memory image.'
