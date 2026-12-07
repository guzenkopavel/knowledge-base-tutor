#!/bin/sh
# Exercise the documented env-file, image-lock and clean-install path.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$root"
test_dir=$(mktemp -d)
project="companion-operator-smoke-$$"
env_file="$test_dir/companion.env"
lock="$test_dir/images.json"
routes="$test_dir/profile-routes.json"
printf '%s\n' '{"profile-independent-http":{"studio":"disposable-evidence-token"}}' > "$routes"
chmod 644 "$routes"
cleanup() {
  docker compose --env-file "$env_file" -p "$project" --profile '*' down --volumes --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$test_dir"
}
trap cleanup EXIT HUP INT TERM
set -- $(python3 -c 'import socket; s=[socket.socket() for _ in range(3)]; [x.bind(("127.0.0.1",0)) for x in s]; print(*[x.getsockname()[1] for x in s]); [x.close() for x in s]')
umask 077
cat > "$env_file" <<EOF
POSTGRES_PASSWORD=test-admin
MEMORY_DB_PASSWORD=test-memory
USER_PROFILE_DB_PASSWORD=test-user
AGENT_PROFILE_DB_PASSWORD=test-agent
HINDSIGHT_DB_PASSWORD=test-hindsight
PAYLOAD_SECRET=disposable-test-secret-32-bytes-or-longer
HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1
HINDSIGHT_LLM_MODEL=test
HINDSIGHT_LLM_API_KEY=test
HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:1/v1
HINDSIGHT_EMBEDDINGS_MODEL=test
HINDSIGHT_EMBEDDINGS_DIMENSIONS=384
HINDSIGHT_EMBEDDINGS_API_KEY=test
MEMORY_PORT=$1
USER_PROFILE_PORT=$2
AGENT_PROFILE_PORT=$3
PROFILE_MEMORY_ROUTES_FILE=$routes
EOF
export COMPOSE_ENV_FILES="$env_file"
python3 deploy/lock-images.py "$lock"
python3 deploy/lock-images.py --verify "$lock"
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  python3 services/common/release_image_lock.py "$RELEASE_IMAGE_LOCK" "$lock" \
    --service memory --service user-profile --service agent-profile --service postgres --service hindsight
fi
docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" up -d --no-build --pull never --wait
python3 - "$test_dir" <<'PY'
import hashlib, json, pathlib, sys
directory = pathlib.Path(sys.argv[1])
for app in ('one', 'two'):
    manifest = {'app_id': 'operator-' + app, 'config_revision': 1,
        'config': {'operator_test': app}, 'tenants': ['same-tenant'],
        'credential': {'sha256': hashlib.sha256(('smoke-' + app).encode()).hexdigest(),
                       'principal': 'same-principal', 'permissions': ['service.diagnostics'],
                       'tenants': ['same-tenant']}}
    (directory / (app + '.json')).write_text(json.dumps(manifest), encoding='utf-8')
PY
for app in one two; do
  chmod 644 "$test_dir/$app.json" # Test manifests contain only disposable token digests.
  docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" cp "$test_dir/$app.json" memory:/tmp/operator-smoke.json
  for owner in memory user_profile agent_profile; do
    case "$owner" in
      memory) password=test-memory;;
      user_profile) password=test-user;;
      agent_profile) password=test-agent;;
    esac
    docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" exec -T \
      -e COMPANION_SERVICE= -e "PGUSER=companion_$owner" -e "PGDATABASE=companion_$owner" -e "PGPASSWORD=$password" \
      memory python -m services.common.register register /tmp/operator-smoke.json
  done
done
python3 - "$1" "$2" "$3" <<'PY'
import json, sys, urllib.request
for port in sys.argv[1:]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/health/ready', timeout=5) as response:
        assert response.status == 200
        assert json.load(response)['status'] == 'ready'
    for app in ('one', 'two'):
        request = urllib.request.Request(f'http://127.0.0.1:{port}/_internal/auth-check',
            headers={'Authorization': 'Bearer smoke-' + app})
        with urllib.request.urlopen(request, timeout=5) as response:
            identity = json.load(response)
            assert identity == {'app_id': 'operator-' + app, 'principal': 'same-principal',
                                'tenants': ['same-tenant'], 'config_revision': 1}, identity
print('Documented env-file, pinned clean install and two registered apps on all three APIs: OK')
PY
# Fixture inserts a stale memory-backed claim with an intentionally invalid proof placeholder.
docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" exec -T user-profile python - <<'PY'
import hashlib
import psycopg
from psycopg.types.json import Jsonb
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.register_projection import register_projection
app = 'profile-independent-http'
with psycopg.connect(host='postgres', dbname='companion_user_profile', user='companion_user_profile', password='test-user') as db:
    register(db, {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
        'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                      'permissions':['profile.project'],'tenants':['studio']}})
    register_subject(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7'})
    register_projection(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
        'persona':'mira','relation':'r1','channel':'web','audience':'private','scene':None,
        'branch':'main','allow_initiative':False})
    db.execute("INSERT INTO user_profile_state(app_id,tenant_id,user_id,profile_version) VALUES (%s,'studio','u7',2)",(app,))
    for claim, fact, basis in (
        ('http-independent-form', {'field':'human.name','value':'Лина','kind':'stated_fact'}, {'type':'setting','form_id':'name'}),
        ('http-stale-memory', {'field':'music.instrument','value':'альт','kind':'stated_fact'}, {'type':'memory','proofs':['unavailable']})):
        db.execute("INSERT INTO user_profile_claims(claim_id,app_id,tenant_id,user_id,current_revision) VALUES (%s,%s,'studio','u7',1)",(claim,app))
        db.execute("INSERT INTO user_profile_claim_revisions (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative) VALUES (%s,1,2,'active',%s,%s,%s,'deny')",(claim,Jsonb(fact),Jsonb({}),Jsonb(basis)))
PY
docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" exec -T user-profile python - <<'PY'
import os, requests
from services.user_profile.notice_worker import read_routes
assert read_routes(os.environ['PROFILE_MEMORY_ROUTES_FILE'])[('profile-independent-http','studio')] == 'disposable-evidence-token'
assert requests.get(os.environ['MEMORY_API_URL'] + '/health/ready', timeout=5).status_code == 200
print('Evidence route is loaded and Memory is reachable before shutdown: OK')
PY
docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" stop memory
docker compose --env-file "$env_file" -f compose.yaml -f "$lock" -p "$project" exec -T user-profile python - <<'PY'
import os, requests
try:
    requests.get(os.environ['MEMORY_API_URL'] + '/health/ready', timeout=5)
except requests.RequestException:
    print('Memory is unreachable from User Profile after shutdown: OK')
else:
    raise AssertionError('Memory unexpectedly reachable')
PY
python3 - "$2" <<'PY'
import datetime, json, sys, urllib.error, urllib.request
port = sys.argv[1]
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
body = {'read_id':'independent-http','scope':{'tenant':'studio','user':'u7','persona':'mira',
    'relation':'r1','channel':'web','audience':'private','scene':None,'branch':'main'},
    'as_of':now,'known_at':now,'mode':'live','fields':['human.name']}
def call(payload):
    request = urllib.request.Request(f'http://127.0.0.1:{port}/v1/users/u7/views',
        data=json.dumps(payload).encode(), headers={'Authorization':'Bearer profile-independent-http',
        'Content-Type':'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)
status, result = call(body)
assert status == 200 and [v['value'] for v in result['features']] == ['Лина'], (status,result)
status, result = call(body | {'read_id':'memory-required-http','fields':['music.instrument']})
assert status == 503 and 'альт' not in json.dumps(result,ensure_ascii=False), (status,result)
print('Memory stopped: independent form field 200; memory-backed field fails closed 503: OK (seeded fixture)')
PY
