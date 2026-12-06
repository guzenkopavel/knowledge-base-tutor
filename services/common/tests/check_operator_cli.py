"""Exercise operator entry points with the Compose PostgreSQL environment."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import psycopg


assert not os.environ.get('DATABASE_URL'), 'fixture must use Compose PG variables'
app='cli-provision-test'
digest=sha256(b'cli-provision-test-token').hexdigest()
manifest={'app_id':app,'config_revision':1,'tenants':['studio'],
          'config':{'memory_mode':'standard'},'credential':{'sha256':digest,
          'principal':'backend','permissions':['session.open'],'tenants':['studio']}}
contact={'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
         'relation':'r','channel':'web','audience':'private',
         'speakers':[{'role':'user','id':'u'}]}
notifier={'app_id':app,'tenant':'studio','principal':'backend','user':'u'}
with tempfile.TemporaryDirectory() as temp:
    path=Path(temp)/'manifest.json'
    def invoke(module, value, *prefix):
        path.write_text(json.dumps(value),encoding='utf-8')
        subprocess.run([sys.executable,'-m',module,*prefix,str(path)],check=True)
    invoke('services.common.register',manifest,'register')
    invoke('services.common.register',manifest,'register')
    invoke('services.memory.register_contact',contact)
    invoke('services.memory.register_profile_notifier',notifier)
    with psycopg.connect('') as db:
        assert db.execute('SELECT count(*) FROM memory_scope_grants WHERE app_id=%s',(app,)).fetchone()==(1,)
        assert db.execute('SELECT count(*) FROM memory_speaker_grants WHERE app_id=%s',(app,)).fetchone()==(1,)
        assert db.execute('SELECT count(*) FROM memory_profile_notifier_grants WHERE app_id=%s',(app,)).fetchone()==(1,)
    path.write_text(digest,encoding='ascii')
    subprocess.run([sys.executable,'-m','services.common.register','revoke',str(path)],check=True)
    with psycopg.connect('') as db:
        assert db.execute('SELECT revoked_at IS NOT NULL FROM credentials WHERE credential_digest=%s',
                          (bytes.fromhex(digest),)).fetchone()==(True,)
print('Compose operator registration, contact, notifier and revocation: OK')
