#!/bin/sh
# Disposable Hindsight schema/API and Memory HTTP fence checks.
# The retained content uses a controlled embedding service, not a language model.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
project="companion-fence-test-$$"
restored_volume="${project}-restored"
recovery_dir=$(mktemp -d)
trap 'rm -rf "$recovery_dir"' EXIT HUP INT TERM
printf '%s\n' '{"pause-a":{"studio":"pause-a-notifier"},"pause-b":{"studio":"pause-b-notifier"}}' > "$recovery_dir/profile-routes.json"
export PROFILE_MEMORY_ROUTES_FILE="$recovery_dir/profile-routes.json"
printf '%s\n' '{"pause-a":{"studio":"pause-a"},"pause-b":{"studio":"pause-b"}}' > "$recovery_dir/memory-profile-routes.json"
export MEMORY_PROFILE_ROUTES_FILE="$recovery_dir/memory-profile-routes.json"
export POSTGRES_PASSWORD=test-admin MEMORY_DB_PASSWORD=test-memory USER_PROFILE_DB_PASSWORD=test-user
export AGENT_PROFILE_DB_PASSWORD=test-agent HINDSIGHT_DB_PASSWORD=test-hindsight
export PAYLOAD_SECRET=disposable-testing-secret-32-bytes-or-longer
export HINDSIGHT_DATABASE_URL=postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight
export HINDSIGHT_LLM_BASE_URL=http://127.0.0.1:1/v1 HINDSIGHT_LLM_MODEL=test HINDSIGHT_LLM_API_KEY=test
export HINDSIGHT_EMBEDDINGS_BASE_URL=http://127.0.0.1:19999/v1 HINDSIGHT_EMBEDDINGS_MODEL=test
export HINDSIGHT_EMBEDDINGS_DIMENSIONS=384 HINDSIGHT_EMBEDDINGS_API_KEY=test
# The checks use the container's loopback, so let Docker reserve a host port
# atomically instead of closing a probe socket long before Memory starts.
export MEMORY_PORT=0
export USER_PROFILE_PORT=0 AGENT_PROFILE_PORT=0
cat > "$recovery_dir/extraction-override.yaml" <<'EOF'
services:
  memory-profile-extraction-worker:
    environment:
      HINDSIGHT_API_URL: http://memory:19012
EOF
if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
  python3 - "$RELEASE_IMAGE_LOCK" "$recovery_dir/extraction-override.yaml" <<'PYLOCK'
import json,re,sys
from pathlib import Path
image=json.loads(Path(sys.argv[1]).read_text())['services']['memory-profile-extraction-worker']['image']
if not re.fullmatch(r'sha256:[0-9a-f]{64}',image):
    raise SystemExit('Invalid extraction worker image in release lock')
p=Path(sys.argv[2]); text=p.read_text(); p.write_text(text.replace('    environment:', '    image: '+image+'\n    environment:',1))
PYLOCK
fi
upflags='' runflags=''
if [ "${LOCKED_IMAGES:-0}" = 1 ]; then
  python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$recovery_dir/extraction-override.yaml" "$recovery_dir/images.json"
  python3 "$root/deploy/lock-images.py" --compose-file "$root/compose.yaml" --compose-file "$recovery_dir/extraction-override.yaml" --verify "$recovery_dir/images.json"
  if [ -n "${RELEASE_IMAGE_LOCK:-}" ]; then
    python3 "$root/services/common/release_image_lock.py" "$RELEASE_IMAGE_LOCK" "$recovery_dir/images.json" \
      --service postgres --service hindsight --service memory --service user-profile --service agent-profile \
      --service memory-engine-worker --service memory-profile-extraction-worker --service profile-notice-worker
  fi
  python3 - "$recovery_dir/images.json" <<'PY'
import json,sys
print('Image lock IDs:',json.dumps(json.load(open(sys.argv[1]))['services'],sort_keys=True),flush=True)
PY
  upflags='--no-build --pull never'
  runflags='--pull never'
fi
if [ -n "${RELEASE_IMAGE_LOCK:-}" ] && [ -z "$upflags" ]; then
  echo "RELEASE_IMAGE_LOCK requires LOCKED_IMAGES=1" >&2; exit 1
fi
compose() {
  if [ -n "$upflags" ]; then
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$recovery_dir/extraction-override.yaml" -f "$recovery_dir/images.json" -p "$project" "$@"
  else
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$recovery_dir/extraction-override.yaml" -p "$project" "$@"
  fi
}
verify_images() {
  [ -n "$upflags" ] || return 0
  for service in "$@"; do
    container=$(compose ps -q "$service")
    test -n "$container"
    expected=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["services"][sys.argv[2]]["image"])' "$recovery_dir/images.json" "$service")
    actual=$(docker inspect -f '{{.Image}}' "$container")
    test "$actual" = "$expected"
  done
}
cleanup() {
  result=$?
  # This disposable fixture uses synthetic data. Preserve database diagnostics
  # before its volume is removed when a test fails.
  if [ "$result" -ne 0 ]; then
    compose logs --no-color --tail 120 postgres >&2 || true
  fi
  compose --profile engine-worker --profile profile-notifier --profile profile-extraction down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker volume rm "$restored_volume" >/dev/null 2>&1 || true
  rm -rf "$recovery_dir"
}
trap cleanup EXIT HUP INT TERM
compose up $upflags -d --wait --wait-timeout 180 hindsight
start_embeddings() { compose exec -d -T hindsight python -c '
import json
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path != "/__control/status": self.send_error(404); return
  result=json.dumps({"started":Path("/tmp/companion-fence-started").exists()}).encode()
  self.send_response(200); self.send_header("Content-Length",str(len(result))); self.end_headers(); self.wfile.write(result)
 def do_POST(self):
  if self.path in ("/__control/hold", "/__control/release"):
   hold=Path("/tmp/companion-fence-hold")
   if self.path.endswith("hold"):
    Path("/tmp/companion-fence-started").unlink(missing_ok=True); hold.touch()
   else: hold.unlink(missing_ok=True)
   self.send_response(204); self.end_headers(); return
  hold=Path("/tmp/companion-fence-hold")
  if hold.exists():
   Path("/tmp/companion-fence-started").touch()
   until=time.monotonic()+90
   while hold.exists() and time.monotonic()<until: time.sleep(.05)
  body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
  items=body["input"] if isinstance(body["input"],list) else [body["input"]]
  result=json.dumps({"object":"list","model":"test","data":[{"object":"embedding","index":i,"embedding":[0.01]*384} for i,_ in enumerate(items)],"usage":{"prompt_tokens":1,"total_tokens":1}}).encode()
  self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(result))); self.end_headers(); self.wfile.write(result)
 def log_message(self,*args): pass
ThreadingHTTPServer(("0.0.0.0",19999),Handler).serve_forever()
'
}
start_embeddings
if [ -z "$upflags" ]; then compose build migrate-hindsight-fence >/dev/null; fi
compose run $runflags --rm --no-deps -T migrate-hindsight-fence
compose exec -T hindsight python - <<'PY'
import json
import urllib.error
import urllib.request

root = 'http://127.0.0.1:8888/v1/default/banks/'
def call(method, path, body=None):
    request = urllib.request.Request(root + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None

status, _ = call('PUT', 'fence-probe', {})
assert status == 200, status
status, _ = call('PUT', 'fence-empty', {})
assert status == 200, status
status, _ = call('PUT', 'fence-large', {})
assert status == 200, status
# Exercise Hindsight's actual HTTP body and persisted mental-model query at
# the largest application window. The unavailable model is intentional: this
# proves transport and storage, not a model's context capacity or output.
items = [{'document_id':str(i),'content':str(i % 10)*16000,
          'at':'2026-01-01T00:00:00Z','speaker':'u','role':'user'} for i in range(32)]
query = 'Synthetic sources: '+json.dumps(items,ensure_ascii=False,separators=(',',':'))
status, receipt = call('POST', 'fence-large/mental-models', {
    'id':'summary', 'name':'test', 'source_query':query,
    'trigger':{'refresh_after_consolidation':False}})
assert status == 200 and receipt.get('operation_id'), (status, receipt)
status, page = call('GET', 'fence-large/mental-models/summary')
assert status == 200 and page.get('source_query') == query, status
print('real Hindsight accepted and stored the maximum synthetic source query')
status, receipt = call('POST', 'fence-probe/mental-models', {
    'id':'summary', 'name':'test', 'source_query':'test',
    'trigger':{'refresh_after_consolidation':False}})
assert status == 200 and receipt.get('operation_id'), (status, receipt)
status, receipt = call('POST', 'fence-probe/consolidate', {})
assert status == 200 and receipt.get('operation_id'), (status, receipt)
print('real Hindsight admitted a consolidation before retirement')
PY
compose exec -T postgres psql -U companion_hindsight -d companion_hindsight -v ON_ERROR_STOP=1 \
  -c "SELECT public.companion_retire_bank('fence-probe'), public.companion_retire_bank('fence-empty')" >/dev/null
compose run $runflags --rm --no-deps -T migrate-hindsight-fence
compose exec -T hindsight python - <<'PY'
import json
import urllib.error
import urllib.request
root = 'http://127.0.0.1:8888/v1/default/banks/'
def call(method, path, body=None):
    req = urllib.request.Request(root + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code

assert call('POST', 'fence-empty/consolidate', {}) >= 400
assert call('POST', 'fence-empty/mental-models', {
    'id':'late', 'name':'test', 'source_query':'test'}) >= 400
assert call('DELETE', 'fence-probe') == 200
assert call('PUT', 'fence-probe', {}) >= 400
assert call('POST', 'fence-probe/mental-models', {
    'id':'late', 'name':'test', 'source_query':'test'}) >= 400
assert call('PUT', 'fence-neighbor', {}) == 200
print('real Hindsight rejected late operations, mental models and recreation; neighbor remained usable')
PY

# Gate an actual retain during embedding. The database fence must see the
# already admitted operation as active and must continue to hold after it ends.
compose exec -T hindsight python - <<'PY'
import json
from pathlib import Path
import time
import urllib.request
import uuid
root = 'http://127.0.0.1:8888/v1/default/banks/snap-active'
def call(method, path, body=None):
    req = urllib.request.Request(root + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)
call('PUT', '', {})
call('PATCH', '/config', {'updates':{'retain_extraction_mode':'chunks','enable_auto_consolidation':False}})
Path('/tmp/companion-fence-started').unlink(missing_ok=True)
Path('/tmp/companion-fence-hold').touch()
operation = str(uuid.uuid4())
reply = call('POST', '/memories', {'async':True,'operation_id':operation,
    'items':[{'document_id':'synthetic','content':'synthetic datum for fence test'}]})
assert reply.get('operation_id') == operation, reply
for _ in range(200):
    status = call('GET', '/operations/' + operation)['status']
    operations = call('GET', '/operations?limit=100')['operations']
    if Path('/tmp/companion-fence-started').exists() and any(item['status'] == 'processing' for item in operations):
        break
    if status in ('failed','cancelled','completed'):
        raise RuntimeError('retain finished before gate: ' + status)
    time.sleep(.1)
else:
    raise RuntimeError('retain did not reach embedding gate')
print('real retain held while processing')
# Cancel is cooperative in this pinned version: refusing it is necessary
# because a cancelled status alone does not prove that the child stopped.
import urllib.error
active = next(item['id'] for item in operations if item['status'] == 'processing')
try:
    call('DELETE', '/operations/' + active)
except urllib.error.HTTPError as error:
    assert error.code >= 400
else:
    raise RuntimeError('managed active retain was cancellable')
assert call('GET', '/operations/' + active)['status'] == 'processing'
print('real Hindsight refused cancellation of an active managed operation')
PY
compose run $runflags --rm --no-deps -T migrate-hindsight-fence python - <<'PY'
import os
from services.memory.hindsight_fence import retire_snapshot
assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], 'snap-active') is False
print('retirement waited for an admitted real retain')
PY
compose exec -T hindsight rm /tmp/companion-fence-hold
compose run $runflags --rm --no-deps -T migrate-hindsight-fence python - <<'PY'
import os
import time
from services.memory.hindsight_fence import retire_snapshot
for _ in range(200):
    if retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], 'snap-active'):
        break
    time.sleep(.25)
else:
    raise RuntimeError('retired retain did not reach terminal state')
print('admitted real retain reached terminal state after retirement')
PY
# Exercise the document fence in a real shared bank without retiring its
# neighbor. The held child remains allowed to finish; later submissions for
# the retired document must fail even with a new operation id.
compose exec -T hindsight python - <<'PY'
import json
from pathlib import Path
import time
import urllib.request
import uuid
root = 'http://127.0.0.1:8888/v1/default/banks/bank-shared'
def call(method, path, body=None):
    req=urllib.request.Request(root+path,method=method,
        data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=15) as response: return json.load(response)
call('PUT','',{})
call('PATCH','/config',{'updates':{'retain_extraction_mode':'chunks','enable_auto_consolidation':False}})
Path('/tmp/companion-fence-started').unlink(missing_ok=True)
Path('/tmp/companion-fence-hold').touch()
operation=str(uuid.uuid4())
assert call('POST','/memories',{'async':True,'operation_id':operation,
    'items':[{'document_id':'doc-old','content':'synthetic shared datum'}]})['operation_id']==operation
for _ in range(200):
    ops=call('GET','/operations?limit=100')['operations']
    if Path('/tmp/companion-fence-started').exists() and any(op['status']=='processing' for op in ops): break
    time.sleep(.1)
else: raise RuntimeError('shared retain did not reach embedding gate')
print('real shared-bank retain held while processing')
PY
compose exec -T postgres psql -U companion_hindsight -d companion_hindsight -v ON_ERROR_STOP=1 \
  -c "SELECT public.companion_retire_document('bank-shared','doc-old')" >/dev/null
compose exec -T hindsight python - <<'PY'
import json
import urllib.error
import urllib.request
import uuid
root='http://127.0.0.1:8888/v1/default/banks/bank-shared/memories'
def submit(document):
    body={'async':True,'operation_id':str(uuid.uuid4()),'items':[{'document_id':document,'content':'synthetic'}]}
    req=urllib.request.Request(root,method='POST',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=15) as response: return response.status
    except urllib.error.HTTPError as error: return error.code
assert submit('doc-old') >= 400
assert submit('doc-neighbor') == 200
print('shared-bank document fence rejected old document and admitted neighbor')
PY
compose exec -T hindsight rm /tmp/companion-fence-hold
compose --profile engine-worker up $upflags -d --wait --wait-timeout 120 memory-engine-worker
verify_images postgres hindsight memory-engine-worker
compose exec -T memory-engine-worker python - <<'PY'
import os
from services.memory.hindsight_fence import retire_snapshot
assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], 'snap-active')
print('Compose worker can read the durable engine fence')
PY
compose restart memory-engine-worker
compose exec -T memory-engine-worker python - <<'PY'
import os
from services.memory.hindsight_fence import retire_snapshot
assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], 'snap-active')
print('worker restart preserves fence access')
PY
compose restart hindsight
compose up $upflags -d --wait --wait-timeout 120 hindsight
start_embeddings
compose exec -T memory-engine-worker python - <<'PY'
import os
from services.memory.hindsight_fence import retire_snapshot
assert retire_snapshot(os.environ['HINDSIGHT_FENCE_DATABASE_URL'], 'snap-active')
print('Hindsight restart preserves the fence')
PY
compose exec -T hindsight python - <<'PY'
import json
import urllib.error
import urllib.request
import uuid
root = 'http://127.0.0.1:8888/v1/default/banks'
def call(method, path, body=None):
    req = urllib.request.Request(root + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None
assert call('DELETE', '/snap-active')[0] == 200
status, _ = call('POST', '/snap-active/memories', {'async':True,'operation_id':str(uuid.uuid4()),
    'items':[{'document_id':'late','content':'synthetic delayed datum'}]})
assert status >= 400, status
status, banks = call('GET', '')
assert status == 200 and 'snap-active' not in json.dumps(banks), banks
print('late retain could not recreate a deleted retired bank')
PY
compose stop memory-engine-worker
if [ -z "$upflags" ]; then compose build memory >/dev/null; fi
compose up $upflags -d --wait --wait-timeout 120 memory
compose exec -T memory python - <<'PY'
import json
from services.memory.hindsight import Hindsight

engine = Hindsight('http://hindsight:8888')
engine._request('PUT','/fence-adapter-large',{})
items = [{'document_id':str(i),'content':'я'*16000,
          'at':'2026-01-01T00:00:00Z','speaker':'u','role':'user'} for i in range(32)]
operation = engine.submit_summary('fence-adapter-large',items)
assert operation in {item[0] for item in engine.summary_operations('fence-adapter-large')}
page = engine._request('GET','/fence-adapter-large/mental-models/summary')
assert json.loads(page['source_query'].split('Sources: ',1)[1]) == items
print('Memory adapter sent a maximum Cyrillic window and listed its real Hindsight summary operation')
PY
compose exec -T memory python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - \
  < "$root/services/common/tests/check_hindsight_unknown_retain.py"
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" -e UNKNOWN_RETAIN_FORGET_TARGET=record memory python - \
  < "$root/services/common/tests/check_hindsight_unknown_retain.py"
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - \
  < "$root/services/common/tests/check_hindsight_correction_inflight.py"
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" -e INFLIGHT_FORGET_TARGET=record memory python - \
  < "$root/services/common/tests/check_hindsight_correction_inflight.py"
compose --profile profile-notifier up $upflags -d --wait --wait-timeout 180 user-profile profile-notice-worker
verify_images user-profile profile-notice-worker
compose cp "$root/services/common/tests/fake_profile_reflect.py" memory:/tmp/fake_profile_reflect.py
compose exec -d -T memory python /tmp/fake_profile_reflect.py
compose --profile profile-extraction up $upflags -d --wait --wait-timeout 180 memory-profile-extraction-worker
verify_images memory-profile-extraction-worker
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - \
  < "$root/services/common/tests/check_hindsight_two_app_pause.py"
compose stop memory-profile-extraction-worker
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - \
  < "$root/services/common/tests/check_fenced_window_recovery.py"
compose exec -T -e HINDSIGHT_FENCE_DATABASE_URL="$HINDSIGHT_DATABASE_URL" memory python - \
  < "$root/services/common/tests/check_hindsight_two_application_policy.py"

# Populate both profile services through their public APIs before the copy.
compose up $upflags -d --wait --wait-timeout 180 user-profile agent-profile
verify_images postgres hindsight memory user-profile agent-profile
compose exec -T user-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose run $runflags --rm --no-deps -T migrate-agent-profile python - < "$root/services/common/tests/seed_bootstrap.py"
compose exec -T memory python - <<'PY'
import requests
for app,value,name in [('a','альт','Мира'),('b','фортепиано','Вера')]:
    h={'Authorization':'Bearer bootstrap-'+app,'Idempotency-Key':'restore-claim'}
    claim=requests.post('http://user-profile:8000/v1/users/u7/claims',headers=h,timeout=20,
        json={'expected_profile_version':0,'input':{'fact':{'field':'music.instrument',
            'value':value,'kind':'stated_fact'},'basis':{'type':'setting','form_id':'restore-form'}}})
    assert claim.status_code==201, claim.text
    card={'name':name,'age_band':'adult','profession':'наставница','domains':['музыка'],
          'tone':{'warmth':'warm','length':'balanced'},'editable':['length']}
    made=requests.post('http://agent-profile:8000/v1/personas',headers=h,timeout=20,
        json={'persona_id':'mira','visibility':'tenant','card':card})
    assert made.status_code==201, made.text
    variant=requests.put('http://agent-profile:8000/v1/personas/mira/variants/mine',headers=h,timeout=20,
        json={'expected_revision':0,'base_revision':1,'overrides':{'length':'compact'}})
    assert variant.status_code==200, variant.text
h={'Authorization':'Bearer bootstrap-a','Idempotency-Key':'restore-limit'}
limited=requests.put('http://user-profile:8000/v1/users/u7/access',headers=h,timeout=20,
    json={'expected_profile_version':1,'access':{'readers':{'mode':'allowlist','personas':[]},
          'allow_group':False,'excluded_fields':['music.instrument']}})
assert limited.status_code==200, limited.text
retired=requests.post('http://agent-profile:8000/v1/personas/mira/retirement',headers=h,timeout=20,
    json={'expected_revision':1})
assert retired.status_code==200, retired.text
print('profile fixtures: isolated claims, restrictions, pinned variants and retirement')
PY

# Restore a cold copy into a separate volume and exercise the actual APIs.
# All outgoing requests and workers have finished before PostgreSQL is stopped.
postgres_id=$(compose ps --all -q postgres)
original_volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$postgres_id")
[ -n "$original_volume" ]
compose --profile engine-worker stop
sh "$root/deploy/postgres/volume-copy.sh" backup "$original_volume" "$recovery_dir/cluster.tar"
docker volume create "$restored_volume" >/dev/null
sh "$root/deploy/postgres/volume-copy.sh" restore "$restored_volume" "$recovery_dir/cluster.tar"
cat > "$recovery_dir/override.yaml" <<EOF
volumes:
  companion-postgres:
    external: true
    name: $restored_volume
EOF
recovered() {
  if [ -n "$upflags" ]; then
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$recovery_dir/images.json" -f "$recovery_dir/override.yaml" -p "$project" "$@"
  else
    docker compose --project-directory "$root" -f "$root/compose.yaml" -f "$recovery_dir/override.yaml" -p "$project" "$@"
  fi
}
recovered up $upflags -d --force-recreate --wait --wait-timeout 180 memory hindsight user-profile agent-profile
verify_images postgres hindsight memory user-profile agent-profile
recovered exec -T memory python - <<'PY'
import json
import uuid
from datetime import datetime, timezone
import psycopg
import requests

with psycopg.connect('') as db:
    source,bank,document,status = db.execute('''SELECT s.service_id,j.bank_id,j.document_id,j.status
      FROM memory_event_sources s JOIN memory_engine_jobs j ON j.source_id=s.service_id
      WHERE s.app_id='a' AND s.source_id='unknown-retain-source' ''').fetchone()
    assert status == 'cleaned', status
    record_source,record_bank,record_document,record_status = db.execute('''SELECT s.service_id,j.bank_id,j.document_id,j.status
      FROM memory_event_sources s JOIN memory_engine_jobs j ON j.source_id=s.service_id
      WHERE s.app_id='a' AND s.source_id='unknown-record-retain-source' ''').fetchone()
    assert record_status == 'cleaned', record_status
    scoped=dict(db.execute('''SELECT app_id,service_id FROM memory_event_sources
      WHERE app_id IN ('fence-policy-a','fence-policy-b') AND source_id='same-source' ''').fetchall())
    assert len(scoped)==2, scoped
headers={'Authorization':'Bearer bootstrap-a'}
opened=requests.post('http://127.0.0.1:8000/v1/sessions',headers=headers | {'Idempotency-Key':'unknown-open'},
    json={'client_session':'unknown-retain-race','select':{'user':'u7','persona':'mira',
          'channel':'web','audience':'private'}},timeout=20)
opened.raise_for_status()
path='http://127.0.0.1:8000/v1/sessions/'+opened.json()['session_id']
answer=requests.post(path+'/recall',headers=headers,json={'purpose':'direct_answer',
    'lookup':{'by_refs':[{'authority':'service','id':source,'rev':1}]}},timeout=20)
answer.raise_for_status()
assert not answer.json()['hits'], answer.text
late=requests.post('http://hindsight:8888/v1/default/banks/'+bank+'/memories',timeout=20,
    json={'async':True,'operation_id':str(uuid.uuid4()),'items':[{'document_id':document,
          'content':'synthetic-late-retain'}]})
assert late.status_code >= 400, late.status_code
record_opened=requests.post('http://127.0.0.1:8000/v1/sessions',headers=headers | {'Idempotency-Key':'unknown-record-open'},
    json={'client_session':'unknown-record-retain-race','select':{'user':'u7','persona':'mira',
          'channel':'web','audience':'private'}},timeout=20)
record_opened.raise_for_status()
record_path='http://127.0.0.1:8000/v1/sessions/'+record_opened.json()['session_id']
record_answer=requests.post(record_path+'/recall',headers=headers,json={'purpose':'direct_answer',
    'lookup':{'by_refs':[{'authority':'service','id':record_source,'rev':1}]}},timeout=20)
record_answer.raise_for_status()
assert not record_answer.json()['hits'], record_answer.text
record_late=requests.post('http://hindsight:8888/v1/default/banks/'+record_bank+'/memories',timeout=20,
    json={'async':True,'operation_id':str(uuid.uuid4()),'items':[{'document_id':record_document,
          'content':'synthetic-late-retain'}]})
assert record_late.status_code >= 400, record_late.status_code
banks=requests.get('http://hindsight:8888/v1/default/banks',timeout=20)
banks.raise_for_status()
assert 'fence-neighbor' in json.dumps(banks.json()), banks.text
for app,value in [('a','альт'),('b','фортепиано')]:
    h={'Authorization':'Bearer bootstrap-'+app}
    claims=requests.get('http://user-profile:8000/v1/users/u7/claims',headers=h,timeout=20)
    claims.raise_for_status()
    assert [item['fact']['value'] for item in claims.json()['items']]==[value], claims.text
    now=datetime.now(timezone.utc).isoformat()
    projection=requests.post('http://user-profile:8000/v1/users/u7/views',headers=h,timeout=20,
        json={'read_id':'restore-projection','scope':{'tenant':'studio','user':'u7','persona':'mira',
              'relation':'relation-'+app,'channel':'web','audience':'private','scene':None,'branch':'main'},
              'as_of':now,'known_at':now,'mode':'live'})
    projection.raise_for_status()
    assert [item['value'] for item in projection.json()['features']]==([] if app=='a' else [value]), projection.text
    persona=requests.post('http://agent-profile:8000/v1/personas/mira/resolve',headers=h,
                          json={'variant_id':'mine'},timeout=20)
    if app=='a':
        assert persona.status_code==404, persona.text
        access=requests.get('http://user-profile:8000/v1/users/u7/access',headers=h,timeout=20)
        access.raise_for_status()
        assert access.json()['access']['excluded_fields']==['music.instrument'], access.text
    else:
        assert persona.status_code==200, persona.text
        assert persona.json()['card']['name']=='Вера' and persona.json()['card']['tone']['length']=='compact', persona.text
bh={'Authorization':'Bearer fence-policy-b-rotated'}
b_open=requests.post('http://127.0.0.1:8000/v1/sessions',headers=bh | {'Idempotency-Key':'same-open'},
    json={'client_session':'same','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},timeout=20)
b_open.raise_for_status()
b_path='http://127.0.0.1:8000/v1/sessions/'+b_open.json()['session_id']+'/recall'
for app,expect in [('fence-policy-a',False),('fence-policy-b',True)]:
    hit=requests.post(b_path,headers=bh,timeout=20,json={'purpose':'direct_answer',
        'lookup':{'by_refs':[{'authority':'service','id':scoped[app],'rev':1}]}})
    hit.raise_for_status()
    assert bool(hit.json()['hits'])==expect, hit.text
print('cold-restored Memory and Hindsight preserve revoked source, durable document fence and neighbor')
print('cold-restored Memory and Hindsight preserve forgotten record and its durable document fence')
print('cold-restored APIs enforce two-app isolation, profile restriction, persona retirement and variant')
PY
