#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-subject-scope-test-$$"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
: "${PYTHON:=python3}" "${TEST_IMAGE:=pgvector/pgvector:pg17}"
docker run -d --name "$container" -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
    -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
    -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
    -p 127.0.0.1::5432 -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" "$TEST_IMAGE" >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
docker exec "$container" sh /tmp/provision.sh >/dev/null
port=$(docker port "$container" 5432/tcp | sed 's/.*://')
cd "$root"
TEST_PG_PORT="$port" "$PYTHON" -m unittest services.common.tests.test_subject_scope_integration -v

(cd services/agent-profile && TEST_AGENT_DATABASE_URL="postgresql://companion_agent_profile:test-agent@127.0.0.1:$port/companion_agent_profile" npm test)
