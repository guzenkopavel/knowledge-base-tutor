#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
source_container=""
target_container="companion-transfer-target-$$"
cleanup() {
    [ -z "$source_container" ] || docker rm -f "$source_container" >/dev/null 2>&1 || true
    docker rm -f "$target_container" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM
: "${PYTHON:=python3}" "${TEST_IMAGE:=pgvector/pgvector:pg17}"
if [ -z "${PROFILE_TEST_SOURCE_PORT:-}" ]; then
    source_container="companion-transfer-source-$$"
fi
for container in $source_container "$target_container"; do
    docker run -d --name "$container" -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
        -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
        -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
        -p 127.0.0.1::5432 -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" \
        "$TEST_IMAGE" -c track_commit_timestamp=on -c max_prepared_transactions=32 >/dev/null
    attempt=0
    until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
        attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
    done
    docker exec "$container" sh /tmp/provision.sh >/dev/null
done
if [ -n "${PROFILE_TEST_NETWORK:-}" ]; then
    docker network connect "$PROFILE_TEST_NETWORK" "$target_container"
    export PROFILE_TEST_TARGET_CONTAINER="$target_container"
fi
if [ -n "$source_container" ]; then
    source_port=$(docker port "$source_container" 5432/tcp | sed 's/.*://')
else
    source_port=$PROFILE_TEST_SOURCE_PORT
fi
target_port=$(docker port "$target_container" 5432/tcp | sed 's/.*://')
cd "$root"
if [ "$#" -gt 0 ]; then
    TEST_PG_PORT="$source_port" TEST_TARGET_PG_PORT="$target_port" "$PYTHON" -m unittest "$@" -v
    exit $?
fi
TEST_PG_PORT="$source_port" TEST_TARGET_PG_PORT="$target_port" \
    "$PYTHON" -m unittest services.common.tests.test_profile_transfer_copy_integration -v
