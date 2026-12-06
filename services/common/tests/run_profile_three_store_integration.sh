#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
authority_container="companion-transfer-authority-$$"
cleanup() { docker rm -f "$authority_container" >/dev/null 2>&1 || true; }
trap cleanup EXIT HUP INT TERM
: "${TEST_IMAGE:=pgvector/pgvector:pg17}"
docker run -d --name "$authority_container" -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
    -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
    -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
    -p 127.0.0.1::5432 -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" \
    "$TEST_IMAGE" -c track_commit_timestamp=on -c max_prepared_transactions=32 >/dev/null
attempt=0
until docker exec "$authority_container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
docker exec "$authority_container" sh /tmp/provision.sh >/dev/null
TEST_AUTHORITY_PG_PORT=$(docker port "$authority_container" 5432/tcp | sed 's/.*://')
export TEST_AUTHORITY_PG_PORT
sh "$root/services/common/tests/run_profile_transfer_integration.sh" \
    services.common.tests.test_profile_transfer_three_store_integration
