#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-session-test-$$"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
: "${PYTHON:=python3}" "${TEST_IMAGE:=pgvector/pgvector:pg17}"
docker run -d --name "$container" -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
    -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
    -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
    -p 127.0.0.1::5432 -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" "$TEST_IMAGE" \
    -c track_commit_timestamp=on -c max_prepared_transactions=32 >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
docker exec "$container" sh /tmp/provision.sh >/dev/null
port=$(docker port "$container" 5432/tcp | sed 's/.*://')
cd "$root"
TEST_CONTAINER="$container" TEST_PG_PORT="$port" "$PYTHON" -m unittest \
    services.common.tests.test_profile_confirmation_coordinator_integration \
    services.common.tests.test_profile_prepared_confirmation_integration -v
