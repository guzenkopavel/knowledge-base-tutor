#!/bin/sh
# Disposable cold cluster copy; never use real application data.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
project="companion-profile-copy-$$"
volume="$project-restored"
tmp=$(mktemp -d)
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export USER_PROFILE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -p "$project" "$@"; }
restored() { docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$tmp/restore.yaml" -p "$project" "$@"; }
cleanup() { restored down --volumes --remove-orphans >/dev/null 2>&1 || true; compose down --volumes --remove-orphans >/dev/null 2>&1 || true; docker volume rm "$volume" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT HUP INT TERM
printf 'volumes:\n  companion-postgres:\n    external: true\n    name: %s\n' "$volume" > "$tmp/restore.yaml"
compose up -d --no-build --wait --wait-timeout 180 user-profile
compose exec -T user-profile python - < services/common/tests/seed_bootstrap.py
compose exec -T user-profile python - create < services/common/tests/check_profile_volume_restore.py > "$tmp/state.json"
compose stop user-profile postgres
sh deploy/postgres/volume-copy.sh backup "${project}_companion-postgres" "$tmp/cluster.tar"
docker volume create "$volume" >/dev/null
sh deploy/postgres/volume-copy.sh restore "$volume" "$tmp/cluster.tar"
restored up -d --no-build --wait --wait-timeout 180 user-profile
restored exec -T -e RESTORE_TEST_STATE="$(cat "$tmp/state.json")" user-profile python - verify < services/common/tests/check_profile_volume_restore.py
