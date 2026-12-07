#!/bin/sh
# Disposable PostgreSQL streaming recovery test. Never use application data.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
project="companion-profile-wal-$$"
standby="$project-standby"
volume="$project-standby-data"
tmp=$(mktemp -d)
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export USER_PROFILE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$tmp/primary.yaml" -p "$project" "$@"; }
switched() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$tmp/primary.yaml" -f "$tmp/switch.yaml" -p "$project" "$@"; }
cleanup() { docker rm -f "$standby" >/dev/null 2>&1 || true; switched down --volumes --remove-orphans >/dev/null 2>&1 || true; docker volume rm "$volume" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT HUP INT TERM
printf 'services:\n  user-profile:\n    environment:\n      PGHOST: %s\n' "$standby" > "$tmp/switch.yaml"
printf 'services:\n  postgres:\n    command: ["postgres", "-c", "track_commit_timestamp=on", "-c", "max_prepared_transactions=32", "-c", "wal_log_hints=on"]\n' > "$tmp/primary.yaml"
compose up -d --no-build --wait --wait-timeout 180 user-profile
compose exec -T user-profile python - < services/common/tests/seed_bootstrap.py
compose exec -T user-profile python - prepare < services/common/tests/check_profile_volume_restore.py > "$tmp/before.json"
# This disposable network needs an explicit replication rule; the normal
# installation intentionally does not expose a replication listener.
compose exec -T postgres sh -c 'printf "host replication postgres 0.0.0.0/0 scram-sha-256\n" >> "$PGDATA/pg_hba.conf"; gosu postgres pg_ctl -D "$PGDATA" reload >/dev/null'
image=$(docker inspect --format '{{.Image}}' "$(compose ps -q postgres)")
docker volume create "$volume" >/dev/null
docker run -d --name "$standby" --network "${project}_default" -v "$volume:/var/lib/postgresql/data" \
  -e PGPASSWORD=test-admin --entrypoint sh "$image" -c '
    set -eu
    chown postgres:postgres /var/lib/postgresql/data
    gosu postgres pg_basebackup -h postgres -U postgres -D /var/lib/postgresql/data -R -X stream -c fast
    exec docker-entrypoint.sh postgres -c track_commit_timestamp=on -c max_prepared_transactions=32 -c wal_log_hints=on
  ' >/dev/null
for attempt in $(seq 1 120); do
  if docker exec "$standby" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then break; fi
  if [ "$(docker inspect --format '{{.State.Running}}' "$standby")" != true ]; then docker logs "$standby"; exit 1; fi
  if [ "$attempt" -eq 120 ]; then docker logs "$standby"; exit 1; fi
  sleep 1
done
# The base backup is complete. All following corrections, forgets and grants
# must reach the target through the primary's WAL stream, not the snapshot.
compose exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/before.json")" user-profile python - mutate \
  < services/common/tests/check_profile_volume_restore.py > "$tmp/after.json"
compose stop user-profile
target=$(compose exec -T postgres psql -U postgres -d postgres -Atc 'SELECT pg_current_wal_flush_lsn()' | tr -d '\r')
compose stop postgres
for attempt in $(seq 1 60); do
  caught=$(docker exec "$standby" psql -U postgres -d postgres -Atc "SELECT pg_last_wal_replay_lsn() >= '$target'::pg_lsn" | tr -d '\r')
  [ "$caught" = t ] && break
  [ "$attempt" -eq 60 ] && { docker logs "$standby"; exit 1; }
  sleep 1
done
docker exec -u postgres "$standby" pg_ctl -D /var/lib/postgresql/data promote -w >/dev/null
switched up -d --no-deps --no-build --wait --wait-timeout 180 user-profile
switched exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/after.json")" user-profile python - verify \
  < services/common/tests/check_profile_volume_restore.py
printf 'Profile streaming restore: post-snapshot changes replayed through WAL up to %s: OK\n' "$target"

# Change a live claim after switching, then rewind and rejoin the original
# cluster as a standby before promoting it back. No old primary can accept
# writes while rewinding; both databases exist only inside this test.
switched exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/after.json")" user-profile python - rollback-mutate \
  < services/common/tests/check_profile_volume_restore.py > "$tmp/rollback.json"
switched stop user-profile
target=$(docker exec "$standby" psql -U postgres -d postgres -Atc 'SELECT pg_current_wal_flush_lsn()' | tr -d '\r')
# Deliberately simulate an unsafe old-primary write after failover. It must be
# discarded when the old node is rewound to the authoritative timeline.
# This is a disposable test only; an operational failover must fence the old node.
compose up -d --no-deps --no-build --wait --wait-timeout 180 postgres
compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d companion_user_profile <<'SQL'
UPDATE user_profile_state SET access='{"readers":{"mode":"product_policy"},"allow_group":true,"excluded_fields":[]}'::jsonb WHERE app_id='a' AND tenant_id='studio' AND user_id='u7';
UPDATE user_profile_claim_revisions r SET fact=jsonb_set(r.fact,'{value}','"stale-divergent"'::jsonb)
  FROM user_profile_claims c WHERE c.app_id='a' AND c.tenant_id='studio' AND c.user_id='u7'
    AND r.claim_id=c.claim_id AND r.revision=c.current_revision;
SQL
compose stop postgres
docker run --rm --network "${project}_default" -v "${project}_companion-postgres:/var/lib/postgresql/data" \
  -e PGPASSWORD=test-admin --entrypoint sh "$image" -c '
    exec gosu postgres pg_rewind --target-pgdata=/var/lib/postgresql/data \
      --source-server="host='"$standby"' user=postgres dbname=postgres" -R
  '
compose up -d --no-deps --no-build --wait --wait-timeout 180 postgres
for attempt in $(seq 1 60); do
  caught=$(compose exec -T postgres psql -U postgres -d postgres -Atc "SELECT pg_last_wal_replay_lsn() >= '$target'::pg_lsn" | tr -d '\r')
  [ "$caught" = t ] && break
  [ "$attempt" -eq 60 ] && exit 1
  sleep 1
done
docker stop "$standby" >/dev/null
compose exec -T -u postgres postgres pg_ctl -D /var/lib/postgresql/data promote -w >/dev/null
compose up -d --no-deps --no-build --wait --wait-timeout 180 user-profile
compose exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/rollback.json")" user-profile python - rollback-verify \
  < services/common/tests/check_profile_volume_restore.py
printf 'Profile rollback: original cluster rejoined and replayed WAL through %s: OK\n' "$target"
