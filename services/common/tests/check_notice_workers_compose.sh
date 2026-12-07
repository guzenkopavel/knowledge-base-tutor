#!/bin/sh
# Sourced by disposable Compose acceptance runs; requires compose(), root and routes.
compose exec -T memory python - <<'PY'
import hashlib, psycopg
from services.common.register import register
from services.memory.register_profile_notifier import register_notifier
with psycopg.connect('') as db:
 for principal,permissions in [('profile',['profile.invalidate']),('backend',['session.open'])]:
  token='notice-net-'+principal
  register(db,{'app_id':'notice-net','config_revision':1,'config':{'memory_mode':'standard'},
   'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
   'principal':principal,'permissions':permissions,'tenants':['studio']}})
 register_notifier(db,{'app_id':'notice-net','tenant':'studio','principal':'profile','user':'u'})
 register_notifier(db,{'app_id':'notice-net','tenant':'studio','principal':'profile','user':'u2'})
PY
python3 "$root/services/common/tests/check_profile_notice_network.py"
compose exec -T user-profile python - <<'PY'
import hashlib, psycopg
from services.common.register import register
from services.common.register_subject import register_subject
with psycopg.connect('') as db:
 register(db,{'app_id':'notice-net','config_revision':1,'config':{},'tenants':['studio'],
  'credential':{'sha256':hashlib.sha256(b'notice-net-backend').hexdigest(),'principal':'backend',
   'permissions':['profile.write'],'tenants':['studio']}})
 register_subject(db,{'app_id':'notice-net','tenant':'studio','principal':'backend','user':'u2'})
 register(db,{'app_id':'notice-net','config_revision':1,'config':{},'tenants':['studio'],
  'credential':{'sha256':hashlib.sha256(b'notice-net-memory').hexdigest(),'principal':'memory',
   'permissions':['memory.invalidate'],'tenants':['studio']}})
 register_subject(db,{'app_id':'notice-net','tenant':'studio','principal':'memory','user':'u2'})
PY
python3 "$root/services/common/tests/check_profile_notice_delivery_network.py"
compose exec -T user-profile python - <<'PY'
import time, psycopg
with psycopg.connect('') as db:
 row=db.execute("""SELECT r.commit_transaction::text,l.committed_at FROM user_profile_claims c
   JOIN user_profile_claim_revisions r ON r.claim_id=c.claim_id AND r.revision=c.current_revision
   JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
   WHERE c.app_id='notice-net' AND c.user_id='u2'""").fetchone()
 assert row and row[1], 'HTTP acknowledgement did not persist commit time'
 db.execute('UPDATE user_profile_commit_ledger SET committed_at=NULL WHERE transaction_id=%s::xid8',(row[0],))
for _ in range(30):
 with psycopg.connect('') as db:
  saved=db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',(row[0],)).fetchone()[0]
 if saved:
  assert saved==row[1], 'recovered commit time differs'
  print('Profile commit time: HTTP acknowledgement and background recovery: OK')
  break
 time.sleep(1)
else:
 raise RuntimeError('profile commit time not recovered')
PY
compose --profile profile-notifier up ${NOTICE_UP_FLAGS:-} -d profile-notice-worker
compose exec -T user-profile python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  result=db.execute("SELECT delivered_at FROM user_profile_outbox WHERE app_id='notice-net'").fetchone()
 if result and result[0]:
  print('Profile notice worker: real HTTP delivery confirmed')
  break
 time.sleep(1)
else:
 raise RuntimeError('profile notice was not delivered')
PY
compose --profile profile-notifier stop profile-notice-worker
python3 "$root/services/common/tests/check_profile_source_notice_network.py"
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 db.execute('''INSERT INTO memory_profile_source_notices
  (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
  VALUES ('network-worker-event','notice-net','studio','u2','network-worker-dependency',1,1,'forgotten')''')
PY
compose --profile profile-notifier up ${NOTICE_UP_FLAGS:-} -d memory-profile-notice-worker
compose exec -T memory python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  row=db.execute("SELECT delivered_at FROM memory_profile_source_notices WHERE event_id='network-worker-event'").fetchone()
 if row and row[0]:
  break
 time.sleep(1)
else:
 raise RuntimeError('memory source notice was not delivered')
PY
compose exec -T user-profile python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 assert db.execute("""SELECT source_epoch,source_revision FROM user_profile_source_barriers
  WHERE app_id='notice-net' AND source_id='network-worker-dependency'""").fetchone()==(1,1)
print('Memory notice worker: real HTTP delivery confirmed')
PY
compose --profile profile-notifier stop memory-profile-notice-worker
compose exec -T user-profile python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 row=db.execute("""UPDATE user_profile_outbox SET delivered_at=NULL,next_attempt=clock_timestamp()
   WHERE app_id='notice-net' AND user_id='u2' AND profile_version=1 RETURNING event_id,attempts""").fetchone()
 assert row and row[1] >= 1
 print('Profile notice queued for replay after simulated lost acknowledgement')
PY
compose exec -T memory python - <<'PY'
import psycopg
with psycopg.connect('') as db:
 row=db.execute("""UPDATE memory_profile_source_notices SET delivered_at=NULL,next_attempt=clock_timestamp()
   WHERE event_id='network-worker-event' RETURNING attempts""").fetchone()
 assert row and row[0] >= 1
 assert db.execute("""SELECT count(*) FROM memory_profile_notice_events
   WHERE app_id='notice-net' AND user_id='u2' AND profile_version=1""").fetchone()==(1,)
PY
compose --profile profile-notifier up ${NOTICE_UP_FLAGS:-} -d profile-notice-worker memory-profile-notice-worker
compose exec -T user-profile python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  row=db.execute("""SELECT delivered_at,attempts FROM user_profile_outbox
    WHERE app_id='notice-net' AND user_id='u2' AND profile_version=1""").fetchone()
  version=db.execute("""SELECT profile_version FROM user_profile_state
    WHERE app_id='notice-net' AND tenant_id='studio' AND user_id='u2'""").fetchone()
 if row and row[0] and row[1] >= 2:
  assert version == (3,), version
  break
 time.sleep(1)
else:
 raise RuntimeError('profile notification replay not acknowledged')
PY
compose exec -T memory python - <<'PY'
import time, psycopg
for _ in range(60):
 with psycopg.connect('') as db:
  row=db.execute("""SELECT delivered_at,attempts FROM memory_profile_source_notices
    WHERE event_id='network-worker-event'""").fetchone()
  events=db.execute("""SELECT count(*) FROM memory_profile_notice_events
    WHERE app_id='notice-net' AND user_id='u2' AND profile_version=1""").fetchone()
 if row and row[0] and row[1] >= 2:
  assert events == (1,), events
  print('Both notice workers: replay after lost acknowledgement is idempotent over HTTP')
  break
 time.sleep(1)
else:
 raise RuntimeError('source notification replay not acknowledged')
PY
compose --profile profile-notifier stop profile-notice-worker memory-profile-notice-worker
