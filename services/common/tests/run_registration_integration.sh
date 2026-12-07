#!/bin/sh
# PYTHON must have psycopg installed. Runs only against a disposable container.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-registration-test-$$"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
: "${PYTHON:=python3}" "${TEST_IMAGE:=pgvector/pgvector:pg17}"
docker run -d --name "$container" -e POSTGRES_PASSWORD=disposable-only -p 127.0.0.1::5432 "$TEST_IMAGE" >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
docker exec -i "$container" psql -U postgres -d postgres -v ON_ERROR_STOP=1 < "$root/services/common/registry.sql" >/dev/null
port=$(docker port "$container" 5432/tcp | sed 's/.*://')
cd "$root"
test_database_url="postgresql://postgres:disposable-only@127.0.0.1:$port/postgres"
TEST_DATABASE_URL="$test_database_url" "$PYTHON" -m unittest services.common.tests.test_registration_integration -v
(cd services/agent-profile && TEST_DATABASE_URL="$test_database_url" npm test)
