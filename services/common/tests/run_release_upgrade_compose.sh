#!/bin/sh
# Disposable upgrade from a supplied previous release, never production data.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
: "${OLD_IMAGE_LOCK:?Set OLD_IMAGE_LOCK to the previous release lock}"
: "${RELEASE_IMAGE_LOCK:?Set RELEASE_IMAGE_LOCK to the final acceptance lock}"
project="companion-upgrade-$$"
rollback_volume="$project-rollback"
tmp=$(mktemp -d)
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export MEMORY_PORT=0 USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
old() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$OLD_IMAGE_LOCK" -p "$project" "$@"; }
new() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$tmp/new.json" -p "$project" "$@"; }
rollback() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$OLD_IMAGE_LOCK" -f "$tmp/rollback.yaml" -p "$project" "$@"; }
cleanup() {
    if [ -f "$tmp/rollback.yaml" ]; then rollback --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; fi
    new --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true
    docker volume rm "$rollback_volume" >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT HUP INT TERM
python3 deploy/lock-images.py --verify "$OLD_IMAGE_LOCK"
python3 deploy/lock-images.py "$tmp/new.json"
python3 deploy/lock-images.py --verify "$tmp/new.json"
python3 services/common/release_image_lock.py "$RELEASE_IMAGE_LOCK" "$tmp/new.json" \
  --service postgres --service hindsight --service migrate-memory --service migrate-user-profile \
  --service migrate-agent-profile --service prepare-agent-profile --service memory --service user-profile \
  --service agent-profile --service memory-housekeeping --service user-profile-housekeeping \
  --service profile-confirmation-recovery
python3 - "$OLD_IMAGE_LOCK" "$tmp/new.json" <<'PY'
import json, sys
old, new = (json.load(open(path, encoding='utf-8'))['services'] for path in sys.argv[1:])
if old['postgres'] != new['postgres'] or old['hindsight'] != new['hindsight']:
    raise SystemExit('This upgrade scenario requires unchanged PostgreSQL and Hindsight images')
if all(old[name] == new[name] for name in ('memory', 'user-profile', 'agent-profile')):
    raise SystemExit('Previous and final application images are identical')
print('Upgrade images:', json.dumps({'old': old, 'new': new}, sort_keys=True))
PY
old up -d --no-build --pull never --wait --wait-timeout 180
for service in postgres hindsight memory user-profile agent-profile memory-housekeeping user-profile-housekeeping profile-confirmation-recovery; do
    container=$(old ps -q "$service")
    test -n "$container"
    actual=$(docker inspect -f '{{.Image}}' "$container")
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$OLD_IMAGE_LOCK" "$service")
    test "$actual" = "$expected"
done
sed "s/'read-previous' if app == 'b' else 'standard'/'standard'/" services/common/tests/seed_bootstrap.py | old exec -T memory python -
old exec -T user-profile python - < services/common/tests/seed_bootstrap.py
old run --rm --no-deps -T migrate-agent-profile python - < services/common/tests/seed_bootstrap.py
old exec -T user-profile python - create < services/common/tests/check_services_volume_restore.py > "$tmp/state.json"
# Stop every process and take a consistent pre-upgrade cluster copy. No old
# writer may race the new schema, and a downgrade must use this old snapshot.
old stop
sh deploy/postgres/volume-copy.sh backup "${project}_companion-postgres" "$tmp/pre-upgrade.tar"
new up -d --no-build --pull never --no-deps --wait --wait-timeout 180 postgres
for service in migrate-memory migrate-user-profile migrate-agent-profile; do
    new run --pull never --rm --no-deps -T "$service"
done
new up -d --no-build --pull never --force-recreate --wait --wait-timeout 180
for service in postgres hindsight memory user-profile agent-profile memory-housekeeping user-profile-housekeeping profile-confirmation-recovery; do
    container=$(new ps -q "$service")
    test -n "$container"
    actual=$(docker inspect -f '{{.Image}}' "$container")
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$tmp/new.json" "$service")
    test "$actual" = "$expected"
done
new exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/state.json")" user-profile python - verify < services/common/tests/check_services_volume_restore.py
printf '%s\n' 'Three HTTP owners upgraded: retained data, isolation, receipts and revocation preserved: OK'
# A schema downgrade in place is not supported. Restore the stopped snapshot
# to a separate volume and start the earlier images against that exact state.
new stop
docker volume create "$rollback_volume" >/dev/null
sh deploy/postgres/volume-copy.sh restore "$rollback_volume" "$tmp/pre-upgrade.tar"
printf 'volumes:\n  companion-postgres:\n    external: true\n    name: %s\n' "$rollback_volume" > "$tmp/rollback.yaml"
rollback up -d --no-build --pull never --force-recreate --wait --wait-timeout 180
for service in postgres hindsight memory user-profile agent-profile memory-housekeeping user-profile-housekeeping profile-confirmation-recovery; do
    container=$(rollback ps -q "$service")
    test -n "$container"
    actual=$(docker inspect -f '{{.Image}}' "$container")
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$OLD_IMAGE_LOCK" "$service")
    test "$actual" = "$expected"
done
rollback exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/state.json")" user-profile python - verify < services/common/tests/check_services_volume_restore.py
printf '%s\n' 'Three HTTP owners rolled back from cold snapshot: retained data, isolation, receipts and revocation preserved: OK'
