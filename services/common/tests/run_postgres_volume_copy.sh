#!/bin/bash
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
id="companion-copy-test-$$"
image='pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd'
tmp=$(mktemp -d)
cleanup() { docker rm -f "$id-a" "$id-b" >/dev/null 2>&1 || true; docker volume rm "$id-a" "$id-b" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT
docker volume create "$id-a" >/dev/null
docker volume create "$id-b" >/dev/null
docker run -d --name "$id-a" -e POSTGRES_PASSWORD=test --mount "type=volume,src=$id-a,dst=/var/lib/postgresql/data" "$image" -c max_prepared_transactions=32 >/dev/null
for i in $(seq 1 60); do docker exec "$id-a" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
for db in companion_memory companion_user_profile companion_agent_profile companion_hindsight; do
    docker exec "$id-a" createdb -U postgres "$db"
    docker exec "$id-a" psql -U postgres -d "$db" -v ON_ERROR_STOP=1 -c "CREATE TABLE copy_check (value text); INSERT INTO copy_check VALUES ('survives');" >/dev/null
done
docker exec "$id-a" psql -U postgres -d companion_memory -v ON_ERROR_STOP=1 -c "BEGIN; INSERT INTO copy_check VALUES ('prepared'); PREPARE TRANSACTION 'copy-test';" >/dev/null
if sh deploy/postgres/volume-copy.sh backup "$id-a" "$tmp/live.tar" >/dev/null 2>&1; then exit 3; fi
docker stop "$id-a" >/dev/null
sh deploy/postgres/volume-copy.sh backup "$id-a" "$tmp/cluster.tar"
if sh deploy/postgres/volume-copy.sh backup "$id-a" "$tmp/cluster.tar" >/dev/null 2>&1; then exit 4; fi
head -c 8192 "$tmp/cluster.tar" > "$tmp/truncated.tar"
if sh deploy/postgres/volume-copy.sh restore "$id-b" "$tmp/truncated.tar" >/dev/null 2>&1; then exit 6; fi
sh deploy/postgres/volume-copy.sh restore "$id-b" "$tmp/cluster.tar"
if sh deploy/postgres/volume-copy.sh restore "$id-b" "$tmp/cluster.tar" >/dev/null 2>&1; then exit 5; fi
docker run -d --name "$id-b" -e POSTGRES_PASSWORD=test --mount "type=volume,src=$id-b,dst=/var/lib/postgresql/data" "$image" -c max_prepared_transactions=32 >/dev/null
for i in $(seq 1 60); do docker exec "$id-b" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
for db in companion_memory companion_user_profile companion_agent_profile companion_hindsight; do
    result=$(docker exec "$id-b" psql -U postgres -d "$db" -Atc 'SELECT value FROM copy_check')
    [ "$result" = survives ]
done
docker exec "$id-b" psql -U postgres -d companion_memory -v ON_ERROR_STOP=1 -c "COMMIT PREPARED 'copy-test'" >/dev/null
[ "$(docker exec "$id-b" psql -U postgres -d companion_memory -Atc 'SELECT count(*) FROM copy_check')" = 2 ]
echo 'cold copy, four restored databases, prepared transaction, live-volume, overwrite and truncated-archive guards: OK'
