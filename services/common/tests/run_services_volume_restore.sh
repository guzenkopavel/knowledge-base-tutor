#!/bin/sh
# Disposable cold cluster copy; never use real application data.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
project="companion-services-copy-$$"
volume="$project-restored"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:19999/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export USER_PROFILE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
export MEMORY_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
export AGENT_PROFILE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
lock="$tmp/images.json"
python3 deploy/lock-images.py "$lock"
python3 deploy/lock-images.py --verify "$lock"
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$lock" \
    --service postgres --service hindsight --service migrate-memory --service migrate-user-profile \
    --service migrate-agent-profile --service migrate-hindsight-fence --service prepare-agent-profile \
    --service memory --service user-profile --service agent-profile --service memory-housekeeping \
    --service user-profile-housekeeping --service profile-confirmation-recovery --service memory-engine-worker
fi
python3 - "$lock" <<'PY'
import json,sys
print('Image lock IDs:', json.dumps(json.load(open(sys.argv[1]))['services'], sort_keys=True), flush=True)
PY
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$lock" -p "$project" "$@"; }
restored() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$tmp/restore.yaml" -f "$lock" -p "$project" "$@"; }
cleanup() { restored --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; compose --profile engine-worker down --volumes --remove-orphans >/dev/null 2>&1 || true; docker volume rm "$volume" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT HUP INT TERM
verify_images() {
  for service in "$@"; do
    container=$(restored ps -q "$service")
    test -n "$container"
    actual=$(docker inspect -f '{{.Image}}' "$container")
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lock" "$service")
    test "$actual" = "$expected"
  done
}
printf 'volumes:\n  companion-postgres:\n    external: true\n    name: %s\n' "$volume" > "$tmp/restore.yaml"
compose up -d --no-build --pull never --wait --wait-timeout 180
compose cp services/common/tests/fake_hindsight_restore_embeddings.py hindsight:/tmp/fake-hindsight-embeddings.py
compose exec -d -T hindsight python /tmp/fake-hindsight-embeddings.py
sed "s/'read-previous' if app == 'b' else 'standard'/'standard'/" services/common/tests/seed_bootstrap.py | compose exec -T memory python -
compose exec -T user-profile python - < services/common/tests/seed_bootstrap.py
compose run --rm --no-deps -T migrate-agent-profile python - < services/common/tests/seed_bootstrap.py
compose --profile engine-worker run --rm --no-deps -T migrate-hindsight-fence
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - create < services/common/tests/check_hindsight_volume_restore.py
compose exec -T user-profile python - create < services/common/tests/check_services_volume_restore.py > "$tmp/state.json"
compose exec -T memory python - create < services/common/tests/check_worker_volume_restore.py > "$tmp/worker.json"
compose stop
sh deploy/postgres/volume-copy.sh backup "${project}_companion-postgres" "$tmp/cluster.tar"
docker volume create "$volume" >/dev/null
sh deploy/postgres/volume-copy.sh restore "$volume" "$tmp/cluster.tar"
restored up -d --no-build --pull never --wait --wait-timeout 180
verify_images postgres hindsight memory user-profile agent-profile memory-housekeeping user-profile-housekeeping profile-confirmation-recovery
restored cp services/common/tests/fake_hindsight_restore_embeddings.py hindsight:/tmp/fake-hindsight-embeddings.py
restored exec -d -T hindsight python /tmp/fake-hindsight-embeddings.py
restored exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - verify < services/common/tests/check_hindsight_volume_restore.py
restored exec -T -e RESTORE_WORKER_STATE="$(cat "$tmp/worker.json")" memory python - inspect < services/common/tests/check_worker_volume_restore.py
restored --profile engine-worker up -d --no-build --pull never --no-deps memory-engine-worker
verify_images memory-engine-worker
restored exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" -e RESTORE_WORKER_STATE="$(cat "$tmp/worker.json")" memory python - verify < services/common/tests/check_worker_volume_restore.py
restored exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/state.json")" user-profile python - verify < services/common/tests/check_services_volume_restore.py
