#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-payload-test-$$"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
docker run -d --name "$container" -e POSTGRES_PASSWORD=test-admin -p 127.0.0.1::5432 pgvector/pgvector:pg17 >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
port=$(docker port "$container" 5432/tcp | sed 's/.*://')
cd "$root/services/agent-profile"
: "${PAYLOAD_TEST_NODE:=node}"
TEST_PAYLOAD_DATABASE_URL="postgresql://postgres:test-admin@127.0.0.1:$port/postgres" NODE_ENV=development \
    "$PAYLOAD_TEST_NODE" --import tsx --test src/payload-store.integration.test.ts
if [ -n "${PAYLOAD_SCHEMA_DUMP:-}" ]; then
    docker exec "$container" pg_dump -U postgres --schema=agent_payload --schema-only --no-owner --no-privileges postgres > "$PAYLOAD_SCHEMA_DUMP"
fi
docker exec "$container" createdb -U postgres payload_migrated
TEST_PAYLOAD_DATABASE_URL="postgresql://postgres:test-admin@127.0.0.1:$port/payload_migrated" NODE_ENV=production PAYLOAD_TEST_MIGRATED=1 \
    "$PAYLOAD_TEST_NODE" --import tsx --test src/payload-store.integration.test.ts
