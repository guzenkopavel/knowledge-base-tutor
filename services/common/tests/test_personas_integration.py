"""Real HTTP contract and atomic cutover between Agent Profile adapters."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import subprocess
import time
import unittest

import httpx
from services.common.migrate import migrate, ROOT
from services.common.register import register
from services.common.register_subject import register_subject
from services.common.tests.test_service_boot_integration import free_port

PORT = os.environ.get('TEST_PG_PORT')
SECRET = 'disposable-testing-secret-32-bytes-or-longer'


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class PersonaIntegrationTest(unittest.TestCase):
    def test_adapter_cutover(self):
        import psycopg
        dsn = f'postgresql://companion_agent_profile:test-agent@127.0.0.1:{PORT}/companion_agent_profile'
        with psycopg.connect(dsn) as db:
            migrate(db, 'agent-profile')
            register(db, {'app_id': 'cutover', 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(b'cutover').hexdigest(), 'principal': 'alice',
                               'permissions': ['persona.author', 'persona.publish_tenant', 'persona.read', 'persona.customize'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': 'cutover', 'tenant': 'studio', 'principal': 'alice', 'user': 'alice'})
            register(db, {'app_id': 'cutover-b', 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(b'cutover-b').hexdigest(), 'principal': 'alice',
                               'permissions': ['persona.author', 'persona.publish_tenant', 'persona.read', 'persona.customize'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': 'cutover-b', 'tenant': 'studio', 'principal': 'alice', 'user': 'alice'})
        port = free_port()
        env = os.environ | {'DATABASE_URL': dsn, 'PORT': str(port), 'PAYLOAD_SECRET': SECRET}
        def switch(target, app='cutover'):
            subprocess.run(['node', '--import', 'tsx', 'src/switch-adapter.ts', target, app],
                           cwd=ROOT/'services/agent-profile', env=env, check=True, timeout=20)
        def start(adapter):
            proc = subprocess.Popen(['node', '--import', 'tsx', 'src/server.ts'], cwd=ROOT/'services/agent-profile',
                env=env | {'AGENT_PROFILE_ADAPTER': adapter}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                try:
                    if httpx.get(f'http://127.0.0.1:{port}/health/ready', timeout=1).status_code == 200:
                        return proc
                except httpx.TransportError: pass
                time.sleep(.1)
            proc.kill(); proc.wait()
            self.fail('Agent Profile did not start')
        def stop(proc):
            proc.terminate(); proc.wait(timeout=5)
        url = f'http://127.0.0.1:{port}/v1/personas'
        def call(method, path, data=None, key=None, app='cutover'):
            headers = {'Authorization': 'Bearer '+app}
            if key: headers['Idempotency-Key'] = key
            return httpx.request(method, url+path, headers=headers, json=data, timeout=5)
        card = {'name':'Мира','age_band':'adult','profession':'наставница','domains':['музыка'],
                'tone':{'warmth':'warm','length':'balanced'},'editable':['length']}
        process = start('sql')
        try:
            made = call('POST','',{'persona_id':'mira','visibility':'tenant','card':card},'create')
            self.assertEqual(made.status_code,201,made.text)
            other = call('POST','',{'persona_id':'mira','visibility':'tenant','card':card | {'name':'Вера'}},'create',app='cutover-b')
            self.assertEqual(other.status_code,201,other.text)
            saved = call('PUT','/mira/variants/mine',{'expected_revision':0,'base_revision':1,
                         'overrides':{'length':'compact'}},'variant')
            self.assertEqual(saved.status_code,200,saved.text)
            switch('payload')
            self.assertEqual(call('GET','/mira/versions/1').status_code,503)
            self.assertEqual(call('GET','/mira/versions/1',app='cutover-b').json()['card']['name'],'Вера')
            stop(process)
            process = start('payload')
            resolved = call('POST','/mira/resolve',{'variant_id':'mine'})
            self.assertEqual(resolved.status_code,200,resolved.text)
            self.assertEqual(call('GET','/mira/versions/1',app='cutover-b').json()['card']['name'],'Вера')
            switch('payload','--default')
            with psycopg.connect(dsn) as db:
                self.assertEqual(db.execute("SELECT adapter FROM agent_profile_app_adapters WHERE app_id='cutover-b'").fetchone()[0],'sql')
            switch('sql','--default')
            self.assertEqual(call('GET','/mira/versions/1').status_code,200)
            self.assertEqual(call('GET','/mira/versions/1',app='cutover-b').status_code,200)
            other_updated = call('POST','/mira/versions',{'expected_revision':1,'card':card | {'name':'Вера 2'}},'publish',app='cutover-b')
            self.assertEqual(other_updated.status_code,201,other_updated.text)
            self.assertEqual(resolved.json()['card']['tone'],{'warmth':'warm','length':'compact'})
            updated = call('POST','/mira/versions',{'expected_revision':1,'card':card | {'name':'Мира 2'}},'publish')
            self.assertEqual(updated.status_code,201,updated.text)
            with psycopg.connect(dsn) as db:
                db.execute("DELETE FROM agent_payload.persona_cards WHERE app='cutover' AND persona='mira' AND revision=2")
            self.assertEqual(call('GET','/mira/versions/2').status_code,503)
            switch('payload')
            self.assertEqual(call('GET','/mira/versions/2').json()['card']['name'],'Мира 2')
            with psycopg.connect(dsn) as db:
                db.execute("UPDATE agent_payload.persona_cards SET visibility='private' WHERE app='cutover' AND persona='mira' AND revision=2")
            self.assertEqual(call('GET','/mira/versions/2').status_code,503)
            with self.assertRaises(subprocess.CalledProcessError):
                switch('payload')
            with psycopg.connect(dsn) as db:
                db.execute("UPDATE agent_payload.persona_cards SET visibility='tenant' WHERE app='cutover' AND persona='mira' AND revision=2")
            self.assertEqual(call('GET','/mira/versions/2').status_code,200)
            switch('sql')
            self.assertEqual(call('GET','/mira/versions/2').status_code,200)
            self.assertEqual(call('GET','/mira/versions/2',app='cutover-b').json()['card']['name'],'Вера 2')
            with psycopg.connect(dsn) as lock:
                lock.execute("SELECT app_id FROM agent_profile_app_adapters WHERE app_id='cutover' FOR SHARE")
                pending = subprocess.Popen(['node','--import','tsx','src/switch-adapter.ts','payload','cutover'],
                    cwd=ROOT/'services/agent-profile',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    for _ in range(200):
                        with psycopg.connect(dsn) as observer:
                            waiting = observer.execute("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() "
                                "AND wait_event_type='Lock' AND query LIKE '%agent_profile_app_adapters%' LIMIT 1").fetchone()
                        if waiting:
                            break
                        self.assertIsNone(pending.poll(),'cutover ended before reaching its lock')
                        time.sleep(.1)
                    else:
                        self.fail('cutover did not wait on the app lock')
                    self.assertEqual(call('GET','/mira/versions/2',app='cutover-b').json()['card']['name'],'Вера 2')
                finally:
                    lock.commit()
                    try: pending.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        pending.kill(); pending.wait(); raise
                self.assertEqual(pending.returncode,0)
            switch('sql')
            stop(process)
            process = start('sql')
            self.assertEqual(call('GET','/mira/versions/2').json()['card']['name'],'Мира 2')
            self.assertEqual(call('POST','/mira/resolve',{'variant_id':'mine'}).json()['base_revision'],1)
        finally:
            if process.poll() is None: stop(process)

    def test_personas(self):
        import psycopg
        dsn = f'postgresql://companion_agent_profile:test-agent@127.0.0.1:{PORT}/companion_agent_profile'
        with psycopg.connect(dsn) as db:
            migrate(db,'agent-profile')
            for app, principal, user in [('persona-a','alice','alice'),('persona-a','bob','bob'),('persona-b','alice','alice')]:
                token=app+'-'+principal
                register(db, {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                  'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':principal,
                     'permissions':['persona.author','persona.publish_tenant','persona.read','persona.customize'],'tenants':['studio']}})
                register_subject(db, {'app_id':app,'tenant':'studio','principal':principal,'user':user})
            register(db, {'app_id':'persona-a','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'persona-a-alice-limited').hexdigest(),'principal':'alice',
                   'permissions':['persona.author','persona.read'],'tenants':['studio']}})
            register(db, {'app_id':'persona-multi','config_revision':1,'config':{},'tenants':['studio','other'],
                'credential':{'sha256':hashlib.sha256(b'persona-multi').hexdigest(),'principal':'backend',
                   'permissions':['persona.author','persona.publish_tenant','persona.read','persona.customize'],'tenants':['studio','other']}})
            for tenant, user in [('studio','u1'),('studio','u2'),('other','u1')]:
                register_subject(db, {'app_id':'persona-multi','tenant':tenant,'principal':'backend','user':user})
            register(db, {'app_id':'persona-limited','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'persona-limited').hexdigest(),'principal':'author',
                   'permissions':['persona.author','persona.read'],'tenants':['studio']}})
            register_subject(db, {'app_id':'persona-limited','tenant':'studio','principal':'author','user':'u1'})
        port=free_port()
        adapter = os.environ.get('TEST_AGENT_ADAPTER', 'sql')
        child_env = os.environ | {'DATABASE_URL':dsn,'PORT':str(port),'AGENT_PROFILE_ADAPTER':adapter,'PAYLOAD_SECRET':SECRET}
        if adapter == 'payload':
            subprocess.run(['node','--import','tsx','src/switch-adapter.ts','payload'],cwd=ROOT/'services/agent-profile',
                           env=child_env,check=True,capture_output=True,timeout=20)
        process=subprocess.Popen(['node','--import','tsx','src/server.ts'],cwd=ROOT/'services/agent-profile',
            env=child_env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        base=f'http://127.0.0.1:{port}/v1/personas'
        try:
            for _ in range(100):
                try:
                    if httpx.get(f'http://127.0.0.1:{port}/health/ready',timeout=1).status_code==200: break
                except httpx.TransportError: pass
                time.sleep(.1)
            else: self.fail('Agent Profile did not start')
            def call(method,path,token='persona-a-alice',body=None,key=None,delegated=None):
                headers={'Authorization':'Bearer '+token}
                if key: headers['Idempotency-Key']=key
                if delegated: headers.update(delegated)
                return httpx.request(method,base+path,headers=headers,json=body,timeout=5)
            card={'name':'Мира','age_band':'adult','profession':'наставница','domains':['музыка'],
                  'tone':{'warmth':'warm','length':'balanced'},'editable':['length']}
            create={'persona_id':'mira','visibility':'tenant','card':card}
            self.assertEqual(call('POST','',token='persona-limited',body=create,key='tenant').status_code,403)
            self.assertEqual(call('POST','',token='persona-limited',body=create | {'visibility':'private'},key='private').status_code,201)
            h1={'X-Companion-Tenant':'studio','X-Companion-User':'u1'}
            h2={'X-Companion-Tenant':'studio','X-Companion-User':'u2'}
            h3={'X-Companion-Tenant':'other','X-Companion-User':'u1'}
            self.assertEqual(call('GET','',token='persona-multi').status_code,403)
            self.assertEqual(call('GET','',token='persona-multi',delegated=h1 | {'X-Companion-User':'missing'}).status_code,403)
            self.assertEqual(call('GET','',token='persona-multi',delegated=h1 | {'X-Companion-Tenant':'foreign'}).status_code,403)
            for n, hdr in enumerate((h1,h2,h3)):
                response=call('POST','',token='persona-multi',delegated=hdr,
                    body=create | {'persona_id': 'private'+str(n), 'visibility':'private'},key='same-intention')
                self.assertEqual(response.status_code,201,response.text)
            self.assertEqual([x['persona_id'] for x in call('GET','',token='persona-multi',delegated=h1).json()['items']],['private0'])
            self.assertEqual(call('GET','/private0/versions/1',token='persona-multi',delegated=h2).status_code,404)
            made=call('POST','',body=create,key='create')
            self.assertEqual(made.status_code,201,made.text)
            self.assertEqual(call('POST','',body=create,key='create').json(),made.json())
            self.assertEqual(call('POST','',body=create | {'visibility':'private'},key='create').json()['code'],'idempotency_conflict')
            other=call('POST','',token='persona-b-alice',body=create | {'card':card | {'name':'Вера'}},key='create')
            self.assertEqual(other.status_code,201,other.text)
            private = call('POST','',body=create | {'persona_id':'secret','visibility':'private'},key='private')
            self.assertEqual(private.status_code,201,private.text)
            self.assertEqual(call('GET','/secret/versions/1',token='persona-a-bob').status_code,404)
            self.assertEqual([row['persona_id'] for row in call('GET','',token='persona-a-bob').json()['items']],['mira'])
            firstpage=call('GET','?limit=1').json()
            self.assertIsNotNone(firstpage['next_cursor'])
            secondpage=call('GET','?limit=1&cursor='+firstpage['next_cursor']).json()
            self.assertEqual([row['persona_id'] for row in secondpage['items']],['secret'])
            self.assertEqual(call('GET','?limit=1&cursor='+firstpage['next_cursor'],token='persona-b-alice').status_code,409)
            self.assertEqual(call('GET','').json()['items'][0]['name'],'Мира')
            self.assertEqual(call('GET','',token='persona-b-alice').json()['items'][0]['name'],'Вера')
            variant={'expected_revision':0,'base_revision':1,'overrides':{'length':'compact'}}
            v=call('PUT','/mira/variants/mine',body=variant,key='variant')
            self.assertEqual(v.status_code,200,v.text)
            forbidden=variant | {'overrides':{'warmth':'reserved'}}
            self.assertEqual(call('PUT','/mira/variants/other',body=forbidden,key='forbidden').status_code,422)
            self.assertEqual(call('POST','/mira/resolve',token='persona-a-bob',body={'variant_id':'mine'}).status_code,404)
            publish={'expected_revision':1,'card':card | {'tone':{'warmth':'reserved','length':'detailed'}}}
            self.assertEqual(call('POST','/mira/versions',token='persona-a-alice-limited',body=publish,key='no-publisher').status_code,403)
            p=call('POST','/mira/versions',body=publish,key='publish')
            self.assertEqual(p.status_code,201,p.text)
            effective=call('POST','/mira/resolve',body={'base_revision':1,'variant_id':'mine','expected_variant_revision':1})
            self.assertEqual(effective.status_code,200,effective.text)
            self.assertEqual(effective.json()['card']['tone'],{'warmth':'warm','length':'compact'})
            self.assertEqual(call('POST','/mira/resolve',body={'base_revision':2,'variant_id':'mine'}).status_code,409)
            self.assertEqual(call('GET','/mira/versions/1').json()['card'],card)
            self.assertEqual([i['revision'] for i in call('GET','/mira/versions').json()['items']],[1,2])
            self.assertEqual(call('GET','/mira/variants',token='persona-a-bob').json()['items'],[])
            self.assertEqual(call('PUT','/mira/variants/mine',body=variant,key='stale').status_code,409)
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses=list(executor.map(lambda n: call('POST','/mira/versions',body=publish | {'expected_revision':2},key='parallel'+str(n)).status_code, [1,2]))
            self.assertEqual(sorted(responses),[201,409])
            retired=call('POST','/mira/retirement',body={'expected_revision':3},key='retire')
            self.assertEqual(retired.status_code,200,retired.text)
            self.assertEqual(call('POST','/mira/retirement',body={'expected_revision':3},key='retire').json(),retired.json())
            self.assertEqual(call('GET','/mira/versions/1').status_code,404)
            self.assertEqual(call('POST','/mira/resolve',body={'variant_id':'mine'}).status_code,404)
            self.assertEqual(call('POST','',body=create,key='create').status_code,404)
            self.assertEqual(call('GET','/mira/versions/1',token='persona-b-alice').json()['card']['name'],'Вера')
        finally:
            process.terminate(); process.wait(timeout=5)
            if adapter == 'payload':
                subprocess.run(['node','--import','tsx','src/switch-adapter.ts','sql'],cwd=ROOT/'services/agent-profile',
                               env=child_env,check=True,capture_output=True,timeout=20)
