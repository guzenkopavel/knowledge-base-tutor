#!/bin/sh
# Disposable Compose startup for the optional Memobase control worker.
set -eu
if { [ "${REQUIRE_PARAPHRASE_REPEAT:-0}" = 1 ] || [ "${REQUIRE_REORDERED_REPEAT:-0}" = 1 ]; } && [ "${REQUIRE_REPEAT_INDEPENDENCE:-0}" != 1 ]; then
  printf '%s\n' 'Repeat variants require REQUIRE_REPEAT_INDEPENDENCE=1' >&2
  exit 2
fi
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-control-worker-$$"
routes=$(mktemp -t companion-control-routes.XXXXXX)
override=$(mktemp -t companion-control-override.XXXXXX)
lockdir=''
printf '%s\n' '{"worker-a":{"studio":"worker-a"},"worker-b":{"studio":"worker-b"},"worker-c":{"studio":"worker-c"}}' > "$routes"
printf '%s\n' 'services:' '  memory-profile-extraction-worker:' '    environment:' '      HINDSIGHT_API_URL: http://127.0.0.1:19012' > "$override"
if [ -n "${STALE_WORKER_IMAGE:-}" ]; then
  case "$STALE_WORKER_IMAGE" in sha256:*) ;; *) echo 'Expected an image ID' >&2; exit 1 ;; esac
  printf '    image: %s\n' "$STALE_WORKER_IMAGE" >> "$override"
fi
export MEMORY_PROFILE_ROUTES_FILE="$routes" PROFILE_MEMORY_ROUTES_FILE="$routes"
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:19999/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export MEMOBASE_CONTROL_DATABASE_URL=postgresql://companion_memobase_control:test-control@postgres:5432/companion_memobase_control
export MEMOBASE_CONTROL_REDIS_URL=redis://127.0.0.1:1 MEMOBASE_LLM_API_KEY=test
export MEMOBASE_LLM_BASE_URL=http://127.0.0.1:19011/v1 MEMOBASE_BEST_LLM_MODEL=test MEMOBASE_SUMMARY_LLM_MODEL=test
export MEMORY_PORT=0 USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
compose() {
  if [ -n "$lockdir" ]; then
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$root/deploy/compose.memobase-control.yaml" -f "$override" -f "$lockdir/images.json" -p "$project" "$@"
  else
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$root/deploy/compose.memobase-control.yaml" -f "$override" -p "$project" "$@"
  fi
}
cleanup() { compose --profile profile-extraction down --volumes --remove-orphans >/dev/null 2>&1 || true; rm -f "$routes" "$override"; if [ -n "$lockdir" ]; then rm -rf "$lockdir"; fi; }
trap cleanup EXIT HUP INT TERM
upflags=''
if [ "${LOCKED_IMAGES:-0}" = 1 ]; then
  lockdir=$(mktemp -d)
  python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$root/deploy/compose.memobase-control.yaml" --compose-file "$override" "$lockdir/images.json"
  python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$root/deploy/compose.memobase-control.yaml" --compose-file "$override" --verify "$lockdir/images.json"
  if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
    python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$lockdir/images.json" \
      --service postgres --service hindsight --service memory --service user-profile --service memory-profile-extraction-worker
  fi
  python3 - "$lockdir/images.json" <<'PY'
import json,sys
print('Image lock IDs:',json.dumps(json.load(open(sys.argv[1]))['services'],sort_keys=True),flush=True)
PY
  upflags='--no-build --pull never'
elif [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  echo 'RELEASE_IMAGE_LOCK requires LOCKED_IMAGES=1' >&2
  exit 1
fi
compose up $upflags -d --wait --wait-timeout 180 postgres
compose exec -T -e MEMOBASE_CONTROL_DB_PASSWORD=test-control postgres sh -s < "$root/deploy/postgres/provision-memobase-control.sh" >/dev/null
compose --profile profile-extraction up $upflags -d --wait --wait-timeout 180 memory memory-profile-extraction-worker
container=$(compose ps -q memory-profile-extraction-worker)
test -n "$container"
test "$(docker inspect -f '{{.State.Running}}' "$container")" = true
compose exec -T -e DATABASE_URL="$MEMOBASE_CONTROL_DATABASE_URL" memory-profile-extraction-worker \
  /opt/memobase-venv/bin/python -c 'from services.memory.memobase_bridge import _check_control_database; _check_control_database()'
if [ -n "$lockdir" ]; then
  for service in postgres hindsight memory user-profile memory-profile-extraction-worker; do
    running=$(compose ps -q "$service")
    test -n "$running"
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$lockdir/images.json" "$service")
    actual=$(docker inspect -f '{{.Image}}' "$running")
    test "$actual" = "$expected"
  done
else
  test "$(docker inspect -f '{{.Config.Image}}' "$container")" = companion-memobase-control:dev
fi
compose cp "$root/services/common/tests/fake_memobase_model.py" memory-profile-extraction-worker:/tmp/fake_memobase_model.py
compose exec -d -T memory-profile-extraction-worker python /tmp/fake_memobase_model.py
compose cp "$root/services/common/tests/fake_profile_reflect.py" memory-profile-extraction-worker:/tmp/fake_profile_reflect.py
compose exec -d -T memory-profile-extraction-worker python /tmp/fake_profile_reflect.py
compose exec -T memory-profile-extraction-worker python - <<'PY'
import os, socket, time
from services.memory.memobase_bridge import extract
for _ in range(100):
    try:
        with socket.create_connection(('127.0.0.1', 19011), timeout=1): break
    except OSError: time.sleep(.1)
else: raise RuntimeError('controlled model did not start')
result = extract([{'id':'source','text':'Я играю на альте','at':'2026-12-01T00:00:00+00:00'}],
    python=os.environ['MEMOBASE_CONTROL_PYTHON'], pythonpath=os.environ['MEMOBASE_CONTROL_PYTHONPATH'],
    database_url=os.environ['MEMOBASE_CONTROL_DATABASE_URL'], redis_url=os.environ['MEMOBASE_CONTROL_REDIS_URL'],
    llm_options={'MEMOBASE_LLM_API_KEY':'test','MEMOBASE_LLM_BASE_URL':'http://127.0.0.1:19011/v1',
                 'MEMOBASE_BEST_LLM_MODEL':'test','MEMOBASE_SUMMARY_LLM_MODEL':'test'})
assert result == [{'source':'source','memo':'plays viola','topic':'hobby','sub_topic':'music'}], result
print('Compose control worker: native extraction through isolated child and controlled model: OK')
PY
compose exec -T user-profile python - profile < "$root/services/common/tests/check_extraction_compose.py"
compose run --rm --no-deps -T migrate-hindsight-fence
compose cp "$root/services/common/tests/fake_hindsight_fence_embeddings.py" hindsight:/tmp/fake_hindsight_fence_embeddings.py
compose exec -d -T hindsight python /tmp/fake_hindsight_fence_embeddings.py
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" \
  -e REQUIRE_REPEAT_INDEPENDENCE="${REQUIRE_REPEAT_INDEPENDENCE:-0}" \
  -e REQUIRE_REORDERED_REPEAT="${REQUIRE_REORDERED_REPEAT:-0}" \
  -e REQUIRE_PARAPHRASE_REPEAT="${REQUIRE_PARAPHRASE_REPEAT:-0}" memory python - memory < "$root/services/common/tests/check_extraction_compose.py"
if [ "${REQUIRE_REPEAT_INDEPENDENCE:-0}" = 1 ]; then
  exit 0
fi
compose exec -T memory python - < "$root/services/common/tests/check_extracted_context_compose.py"
compose exec -T memory-profile-extraction-worker python -c "from pathlib import Path
paths=Path('/tmp/fake-profile-reflect-paths').read_text().splitlines()
assert paths == ['memobase','memobase','memobase','hindsight','hindsight','memobase','memobase','memobase','memobase','memobase','memobase'], paths
print('Compose worker: selected extraction path for each window: OK')"
