#!/bin/sh
# Disposable, single-owner Compose deployment with enforced Profile authority.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-authority-test-$$"
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
export COMPACT_LLM_URL=http://127.0.0.1:1/v1 COMPACT_LLM_MODEL=test COMPACT_LLM_API_KEY=test
export PROFILE_AUTHORITY_ENFORCED=1 PROFILE_DEFAULT_OWNER_ID=default
export USER_PROFILE_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
export MEMORY_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
compose() { docker compose --project-directory "$root" -f "$root/compose.yaml" -p "$project" "$@"; }
cleanup() { compose --profile profile-notifier down --volumes --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT HUP INT TERM
compose --profile profile-notifier config --format json | python3 -c 'import json,sys; s=json.load(sys.stdin)["services"]; names=("user-profile","user-profile-housekeeping","profile-confirmation-recovery","profile-notice-worker"); assert all(s[n]["environment"]["PROFILE_AUTHORITY_ENFORCED"] == "1" and s[n]["environment"]["PROFILE_DEFAULT_OWNER_ID"] == "default" for n in names)'
compose --profile profile-notifier up -d --build --wait --wait-timeout 180 user-profile user-profile-housekeeping profile-confirmation-recovery profile-notice-worker
image_id=$(docker image inspect companion-python:dev --format '{{.Id}}')
python3 "$root/deploy/check-profile-transfer.py" --project "$project" --image-id "$image_id"
compose --profile profile-notifier stop profile-confirmation-recovery >/dev/null
if python3 "$root/deploy/check-profile-transfer.py" --project "$project" --image-id "$image_id" >/dev/null 2>&1; then
  echo 'Profile process check accepted a stopped recovery worker' >&2
  exit 1
fi
compose --profile profile-notifier up -d --wait --wait-timeout 180 profile-confirmation-recovery >/dev/null
python3 "$root/deploy/check-profile-transfer.py" --project "$project" --image-id "$image_id"
compose exec -T user-profile python - <<'PY'
import hashlib, json, os, subprocess, sys, tempfile
import requests
from psycopg.conninfo import make_conninfo

dsn=make_conninfo(host=os.environ['PGHOST'], port='5432', dbname=os.environ['PGDATABASE'],
                  user=os.environ['PGUSER'], password=os.environ['PGPASSWORD'])
with tempfile.TemporaryDirectory() as directory:
    bindings=os.path.join(directory,'bindings.json')
    with open(bindings,'w') as output:
        json.dump({'authority_dsn':dsn,'owners':{'default':dsn}},output)
    os.chmod(bindings,0o600)
    subprocess.run([sys.executable,'-m','services.user_profile.bind_owner_storage',bindings,'default'],check=True)
    for app in ('app-a','app-b'):
        manifest=os.path.join(directory,app+'.json')
        with open(manifest,'w') as output:
            json.dump({'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                       'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                                     'principal':'backend','permissions':['service.diagnostics'],
                                     'tenants':['studio']}},output)
        subprocess.run([sys.executable,'-m','services.common.register','register',manifest],check=True)
        response=requests.get('http://127.0.0.1:8000/_internal/auth-check',
                              headers={'Authorization':'Bearer '+app},timeout=10)
        assert response.status_code==200, (app,response.status_code,response.text)
    response=requests.get('http://127.0.0.1:8000/_internal/auth-check',
                          headers={'Authorization':'Bearer missing'},timeout=10)
    assert response.status_code==401, response.status_code
print('Compose Profile authority: one owner, two application registrations and HTTP authorization: OK')
PY
