#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
D="$HOME/.local/share/persea-mv-memory"
stack=persea-mv
db_port=18639
hs_port=18641
subnet=10.235.248.0/28
if [[ "${COURSES_TTS_ISOLATED:-0}" == 1 ]]; then
  [[ "${COURSES_TTS_PILOT:-}" == synthetic ]]
  D="${COURSES_TTS_DIRECTORY:?}/memory"
  stack=persea-tts
  db_port=19639
  hs_port=19641
  subnet=10.235.249.0/28
  export COURSE_MEMORY_DB_PORT="$db_port"
  mkdir -p "$D"
  [[ -s "$D/proxy" ]] || openssl rand -hex 32 > "$D/proxy"
  unset OPENROUTER_API_KEY XAI_API_KEY COURSES_ROUTER_ENV
fi
mkdir -p "$D"
# Reuse only the transport. Scope and access are always revalidated.
export MEMORY_READ_POOL_SIZE="${MEMORY_READ_POOL_SIZE:-8}" MEMORY_COURSE_POOL_SIZE="${MEMORY_COURSE_POOL_SIZE:-4}"
export PROFILE_CREDENTIAL_POOL_SIZE="${PROFILE_CREDENTIAL_POOL_SIZE:-4}" PROFILE_REUSE_VIEW_GATE="${PROFILE_REUSE_VIEW_GATE:-1}"
export COURSE_PROFILE_KEEPALIVE="${COURSE_PROFILE_KEEPALIVE:-1}"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1
export HINDSIGHT_API_URL=http://127.0.0.1:${hs_port}
export COURSES_COMPANION_CONFIG="$D/client.json"
py="$D/venv/bin/python"
if [[ ! -x "$py" ]]; then
  uv venv --python 3.13 "$D/venv"
  uv pip install --python "$py" -r services/common/requirements.txt httpx==0.28.1
fi
[[ -d services/agent-profile/node_modules/tsx ]] || npm ci --prefix services/agent-profile --no-fund --no-audit
[[ -f "$D/password" ]] || openssl rand -hex 24 > "$D/password"
export POSTGRES_PASSWORD="$(cat "$D/password")"
export MEMORY_DB_PASSWORD=m$POSTGRES_PASSWORD USER_PROFILE_DB_PASSWORD=u$POSTGRES_PASSWORD AGENT_PROFILE_DB_PASSWORD=a$POSTGRES_PASSWORD HINDSIGHT_DB_PASSWORD=h$POSTGRES_PASSWORD
export HINDSIGHT_FENCE_DATABASE_URL="postgresql://companion_hindsight:$HINDSIGHT_DB_PASSWORD@127.0.0.1:${db_port}/companion_hindsight"
docker network inspect "${stack}-net" >/dev/null 2>&1 || docker network create --subnet "$subnet" "${stack}-net" >/dev/null
if docker container inspect "${stack}-pg" >/dev/null 2>&1; then
  docker start "${stack}-pg" >/dev/null
else
  docker run -d --name "${stack}-pg" --network "${stack}-net" -p 127.0.0.1:${db_port}:5432 -e POSTGRES_PASSWORD -e MEMORY_DB_PASSWORD -e USER_PROFILE_DB_PASSWORD -e AGENT_PROFILE_DB_PASSWORD -e HINDSIGHT_DB_PASSWORD -v "$PWD/deploy/postgres/provision.sh:/docker-entrypoint-initdb.d/01-provision.sh:ro" pgvector/pgvector:pg17 postgres -c track_commit_timestamp=on -c max_prepared_transactions=32 >/dev/null
fi
for i in {1..60}; do docker exec "${stack}-pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null && break; sleep 1; done
if ! docker container inspect "${stack}-hs" >/dev/null 2>&1; then
  "$py" scripts/course-memory/hindsight_run.py >/dev/null
else
  docker start "${stack}-hs" >/dev/null
fi
for i in {1..150}; do curl -fs "$HINDSIGHT_API_URL/health" >/dev/null && break; sleep 1; done
curl -fsS "$HINDSIGHT_API_URL/health" >/dev/null
"$py" -m services.memory.install_hindsight_fence
exec "$py" -u scripts/course-memory/serve.py
