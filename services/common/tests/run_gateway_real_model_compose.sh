#!/bin/sh
# Optional, billable synthetic model probe. Never print credentials or response bodies.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-gateway-model-$$"
secret_dir=$(mktemp -d -t companion-gateway-model.XXXXXX)
routes="$secret_dir/routes.json"
cleanup() { docker compose --project-directory "$root" -f "$root/compose.yaml" -p "$project" down --volumes --remove-orphans >/dev/null 2>&1 || true; rm -rf "$secret_dir"; }
trap cleanup EXIT HUP INT TERM
export MODEL_PROBE_ROUTES="$routes"
python3 - <<'PY'
import json,os
from pathlib import Path
key=os.environ.get('OPENROUTER_API_KEY')
if not key:
    source=Path(os.environ.get('JOURIO_ENV_FILE','/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
    for line in source.read_text(encoding='utf-8').splitlines():
        if line.startswith('OPENROUTER_API_KEY='):
            key=line.split('=',1)[1].strip().strip('"').strip("'")
            break
if not key:
    raise SystemExit('OpenRouter credential unavailable')
path=Path(os.environ['MODEL_PROBE_ROUTES'])
path.write_text(json.dumps({'gateway-model-probe':{'studio':{'chat':{
    'url':'https://openrouter.ai/api/v1/chat/completions','token':key,
    'model':'google/gemini-3.5-flash','memory_injection':True}}}}),encoding='utf-8')
PY
chmod 644 "$routes"
export MEMORY_GATEWAY_ROUTES_FILE="$routes" MEMORY_GATEWAY_HASH_KEY=disposable-test-only-hash-key-32bytes
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export MEMORY_PORT=0 USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -p "$project" "$@"; }
compose up -d --build --wait --wait-timeout 180 memory
result=$(compose exec -T memory python - < "$root/services/common/tests/check_gateway_real_model.py")
printf '%s\n' "$result"
case "$result" in
  *'Real model through Memory gateway: corrected fact used in first answer: OK'*) ;;
  *) echo 'Real model probe did not finish' >&2; exit 1 ;;
esac
case "$result" in
  *'Real model through Memory gateway: client packet and selected capture after correction: OK'*) ;;
  *) echo 'Real model client packet probe did not finish' >&2; exit 1 ;;
esac
