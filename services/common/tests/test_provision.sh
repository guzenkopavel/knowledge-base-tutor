#!/bin/sh
# Disposable local integration test. Nothing is installed in the user's databases.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-provision-test-$$"
: "${TEST_IMAGE:=pgvector/pgvector:pg17}"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
docker run -d --name "$container" \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
  -e MEMORY_DB_PASSWORD=test-memory \
  -e USER_PROFILE_DB_PASSWORD=test-user \
  -e AGENT_PROFILE_DB_PASSWORD=test-agent \
  -e HINDSIGHT_DB_PASSWORD=test-hindsight \
  -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" \
  "$TEST_IMAGE" >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 30 ]; then echo 'PostgreSQL did not start' >&2; exit 1; fi
    sleep 1
done
docker exec "$container" sh /tmp/provision.sh >/dev/null
docker exec "$container" sh /tmp/provision.sh >/dev/null
for entry in 'companion_memory:test-memory' 'companion_user_profile:test-user' 'companion_agent_profile:test-agent' 'companion_hindsight:test-hindsight'; do
    role=${entry%%:*}
    password=${entry#*:}
    docker exec -e PGPASSWORD="$password" "$container" psql -h 127.0.0.1 -U "$role" -d "$role" -v ON_ERROR_STOP=1 -c 'CREATE TABLE ownership_probe (id int);' >/dev/null
    for target in companion_memory companion_user_profile companion_agent_profile companion_hindsight; do
        [ "$role" = "$target" ] && continue
        if docker exec -e PGPASSWORD="$password" "$container" psql -h 127.0.0.1 -U "$role" -d "$target" -v ON_ERROR_STOP=1 -c 'SELECT 1' >/dev/null 2>&1; then
            echo "unexpected cross-database access: $role -> $target" >&2
            exit 1
        fi
    done
done
for entry in 'companion_memory:test-memory' 'companion_user_profile:test-user' 'companion_agent_profile:test-agent'; do
    role=${entry%%:*}
    password=${entry#*:}
    for run in 1 2; do
        docker exec -i -e PGPASSWORD="$password" "$container" psql -h 127.0.0.1 -U "$role" -d "$role" -v ON_ERROR_STOP=1 < "$root/services/common/registry.sql" >/dev/null
    done
done
for vector_db in companion_memory companion_hindsight; do
    docker exec "$container" psql -U postgres -d "$vector_db" -v ON_ERROR_STOP=1 -c "SELECT '[1,2]'::vector" >/dev/null
done
docker exec "$container" psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'ALTER ROLE companion_memory CREATEDB'  >/dev/null
if docker exec "$container" sh /tmp/provision.sh >/dev/null 2>&1; then
    echo 'unsafe existing role unexpectedly accepted' >&2
    exit 1
fi
docker exec "$container" psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'ALTER ROLE companion_memory NOCREATEDB' >/dev/null
docker exec "$container" psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'ALTER DATABASE companion_memory OWNER TO postgres' >/dev/null
if docker exec "$container" sh /tmp/provision.sh >/dev/null 2>&1; then
    echo 'unexpected database owner accepted' >&2
    exit 1
fi
echo 'provisioning, repeat migration, service isolation and unsafe configuration checks: OK'
