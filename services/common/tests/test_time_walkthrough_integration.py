"""Execute the OpenAPI time walkthrough on Memory with a controlled DB clock.

Public identifiers are bound to actual receipts. This checks HTTP behavior,
not model-generated wording or an external channel's delivery.
"""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient
import yaml
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.occurrence_identity import occurrence_id
from services.memory.register_contact import register_contact

ROOT = Path(__file__).resolve().parents[3]
from services.common.tests.change_paths import memory_api_change

DOC = yaml.safe_load((memory_api_change(ROOT) / 'openapi.yaml').read_text())
EXAMPLES = {key: value['value'] for key, value in DOC['components']['examples'].items()}
FLOW = DOC['x-time-walkthrough']


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class TimeWalkthroughIntegrationTest(unittest.TestCase):
    def test_walkthrough(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        tables = (('memory_event_revisions', 'recorded_at'), ('memory_records', 'created_at'),
                  ('memory_record_revisions', 'revised_at'), ('memory_commit_ledger', 'staged_at'))
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            db.execute('CREATE SCHEMA walkthrough_clock')
            db.execute('CREATE TABLE walkthrough_clock.instant (value timestamptz NOT NULL)')
            db.execute("INSERT INTO walkthrough_clock.instant VALUES ('2026-12-04T23:57:59+07:00')")
            db.execute("CREATE FUNCTION walkthrough_clock.clock_timestamp() RETURNS timestamptz LANGUAGE sql STABLE AS 'SELECT value FROM walkthrough_clock.instant'")
            db.execute("CREATE FUNCTION walkthrough_clock.memory_knowledge_time(xid8) RETURNS timestamptz LANGUAGE sql STABLE AS 'SELECT staged_at FROM public.memory_commit_ledger WHERE transaction_id=$1'")
            for table, column in tables:
                db.execute(f'ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT walkthrough_clock.clock_timestamp()')
        controlled = dsn + '?options=' + quote('-c search_path=walkthrough_clock,pg_catalog,public')
        try:
            external = os.environ.get('TEST_MEMORY_HTTP_URL')
            if external:
                import requests
                class NetworkClient:
                    def post(self, path, **kwargs):
                        return requests.post(external.rstrip('/') + path, timeout=30, **kwargs)
                client = NetworkClient()
            else:
                with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': controlled}):
                    client = TestClient(create_app())
            for branch, steps in FLOW['alternatives'].items():
                with self.subTest(branch=branch):
                    self._run_branch(psycopg, dsn, client, branch, steps)
            self._check_occurrence_boundaries(psycopg, dsn, client)
        finally:
            with psycopg.connect(dsn) as db:
                for table, column in tables:
                    db.execute(f'ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT pg_catalog.clock_timestamp()')
                db.execute('DROP SCHEMA walkthrough_clock CASCADE')

    def _check_occurrence_boundaries(self, psycopg, dsn, client):
        """Exercise exact due/expiry boundaries over the same real HTTP surface."""
        apps = ('clock-occurrence-a', 'clock-occurrence-b')
        config = {'memory_mode':'standard','allowed_memory_policies':['standard','reminders'],
            'memory_policies':{'reminders':{'mode':'standard','reminders':{
                'create':True,'dispatch':True,'channels':['web'],
                'quiet_hours':{'zone':'UTC','start':'22:00','end':'08:00'}}}}}
        def set_clock(value):
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE walkthrough_clock.instant SET value=%s',(value,))
        def post(app, path, body, key=None, token=None):
            return client.post('/v1'+path,json=body,headers={'Authorization':'Bearer '+(token or app)} |
                               ({'Idempotency-Key':key} if key else {}))
        set_clock('2026-12-05T11:59:59Z')
        with psycopg.connect(dsn) as db:
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':config,'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                        'permissions':['session.open','memory.write_explicit','owner.manage','product.policy',
                                       'product.dispatch'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'pair','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
            second_token=apps[0]+'-dispatcher-2'
            register(db,{'app_id':apps[0],'config_revision':1,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(second_token.encode()).hexdigest(),
                    'principal':'dispatcher-2','permissions':['product.dispatch'],'tenants':['studio']}})
            register_contact(db,{'app_id':apps[0],'tenant':'studio','principal':'dispatcher-2','user':'u',
                'persona':'p','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
        paths, write_refs = {}, {}
        for app in apps:
            opened=post(app,'/sessions',{'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(opened.status_code,200,opened.text)
            paths[app]='/sessions/'+opened.json()['session_id']
            policy=post(app,paths[app]+'/commands',{'op':'set_policy','policy_ref':'reminders',
                'if_version':0},'policy')
            self.assertEqual(policy.status_code,200,policy.text)
            write_refs[app]=policy.json()['write_ref']
            reminder=post(app,paths[app]+'/commands',{'op':'remember','area':'relation',
                'write_ref':policy.json()['write_ref'],'fact':{'field':'remind','kind':'reminder_request',
                    'value':app,'outcome':'planned','when':{'precision':'instant',
                        'at':'2026-12-05T12:00:00Z','zone':'UTC'},'deliver_before':'2026-12-05T12:05:00Z'},
                'basis':{'inline':{'id':'same-source','rev':1,'speaker':'u','origin':'conversation',
                    'at':'2026-12-05T11:59:59Z','modality':'text','text':'Напомни о встрече'}}},'remember')
            self.assertEqual(reminder.status_code,200,reminder.text)
            before=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual((before.status_code,before.json()['items']),(200,[]))
        set_clock('2026-12-05T12:00:00Z')
        pages={app:post(app,paths[app]+'/occurrences',{'action':'poll'}) for app in apps}
        for page in pages.values():
            self.assertEqual(page.status_code,200,page.text)
            self.assertEqual(len(page.json()['items']),1)
        first=pages[apps[0]].json()['items'][0]
        second=pages[apps[1]].json()['items'][0]
        self.assertNotEqual(first['occurrence_id'],second['occurrence_id'])
        def claim(attempt):
            return post(apps[0],paths[apps[0]]+'/occurrences',{'action':'claim',
                'occurrence_id':first['occurrence_id'],'record_rev':first['record_rev'],'attempt_id':attempt},
                token=second_token if attempt=='two' else apps[0])
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims=list(pool.map(claim,('one','two')))
        self.assertEqual(sorted(response.status_code for response in claims),[200,409])
        winner=next(response.json() for response in claims if response.status_code==200)
        self.assertEqual(winner['content'],apps[0])
        set_clock('2026-12-05T12:05:00Z')
        for app in apps:
            expired=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual((expired.status_code,expired.json()['items']),(200,[]))
        expired_claim=claim(winner['attempt_id'])
        self.assertNotEqual(expired_claim.status_code,200)
        self.assertNotIn(apps[0],expired_claim.text)
        ack={'action':'ack','occurrence_id':first['occurrence_id'],'attempt_id':winner['attempt_id'],
             'outcome':'delivered','channel_receipt':'late-receipt'}
        winner_token=second_token if winner['attempt_id']=='two' else apps[0]
        received=post(apps[0],paths[apps[0]]+'/occurrences',ack,token=winner_token)
        self.assertEqual(received.status_code,200,received.text)
        self.assertEqual(received.json()['state'],'delivered')
        self.assertEqual(post(apps[0],paths[apps[0]]+'/occurrences',ack,token=winner_token).json(),received.json())
        loser_token=apps[0] if winner_token==second_token else second_token
        self.assertEqual(post(apps[0],paths[apps[0]]+'/occurrences',ack,token=loser_token).status_code,404)
        other=post(apps[1],paths[apps[1]]+'/occurrences',ack)
        self.assertEqual(other.status_code,404,other.text)
        # A fresh pair of occurrences combines the two revocation races with
        # the same controlled clock and the same application identifiers.
        records={}
        for app in apps:
            response=post(app,paths[app]+'/commands',{'op':'remember','area':'relation',
                'write_ref':write_refs[app],'fact':{'field':'remind-again','kind':'reminder_request',
                    'value':'second-'+app,'outcome':'planned','when':{'precision':'instant',
                        'at':'2026-12-05T12:05:02Z','zone':'UTC'},'deliver_before':'2026-12-05T12:10:00Z'},
                'basis':{'inline':{'id':'second-source','rev':1,'speaker':'u','origin':'conversation',
                    'at':'2026-12-05T12:05:00Z','modality':'text','text':'Напомни о втором деле'}}},'second')
            self.assertEqual(response.status_code,200,response.text)
            records[app]=response.json()
        set_clock('2026-12-05T12:05:02Z')
        offers={}
        for app in apps:
            response=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(len(response.json()['items']),1)
            offers[app]=response.json()['items'][0]
        def forget(app):
            record=records[app]
            return post(app,paths[app]+'/commands',{'op':'forget','area':'relation',
                'if_version':record['stamp']['version'],'target':{'source':record['source']}},'forget-second')
        def claim_second(app):
            offer=offers[app]
            return post(app,paths[app]+'/occurrences',{'action':'claim','occurrence_id':offer['occurrence_id'],
                'record_rev':offer['record_rev'],'attempt_id':'second-attempt'})
        self.assertEqual(forget(apps[1]).status_code,200)
        blocked=claim_second(apps[1])
        self.assertEqual(blocked.status_code,404,blocked.text)
        self.assertNotIn('second-'+apps[1],blocked.text)
        handed=claim_second(apps[0])
        self.assertEqual(handed.status_code,200,handed.text)
        self.assertEqual(handed.json()['content'],'second-'+apps[0])
        self.assertEqual(forget(apps[0]).status_code,200)
        blocked=claim_second(apps[0])
        self.assertEqual(blocked.status_code,404,blocked.text)
        self.assertNotIn('second-'+apps[0],blocked.text)
        late={'action':'ack','occurrence_id':offers[apps[0]]['occurrence_id'],
              'attempt_id':'second-attempt','outcome':'delivered','channel_receipt':'second-receipt'}
        received=post(apps[0],paths[apps[0]]+'/occurrences',late)
        self.assertEqual(received.status_code,200,received.text)
        self.assertEqual(received.json()['state'],'delivered')
        for app in apps:
            response=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual((response.status_code,response.json()['items']),(200,[]))
        # Crossing into quiet hours shortens an already granted handoff and
        # prevents a polled candidate from becoming a new handoff. The second
        # application's unclaimed candidate becomes eligible at quiet end.
        set_clock('2026-12-05T21:59:59Z')
        for app in apps:
            response=post(app,paths[app]+'/commands',{'op':'remember','area':'relation',
                'write_ref':write_refs[app],'fact':{'field':'quiet-reminder','kind':'reminder_request',
                    'value':'quiet-'+app,'outcome':'planned','when':{'precision':'instant',
                        'at':'2026-12-05T21:59:59Z','zone':'UTC'},'deliver_before':'2026-12-06T08:05:00Z'},
                'basis':{'inline':{'id':'quiet-source','rev':1,'speaker':'u','origin':'conversation',
                    'at':'2026-12-05T21:59:59Z','modality':'text','text':'Напомни о тихом времени'}}},'quiet')
            self.assertEqual(response.status_code,200,response.text)
        quiet_offers={}
        for app in apps:
            response=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(len(response.json()['items']),1)
            quiet_offers[app]=response.json()['items'][0]
        def quiet_claim(app):
            item=quiet_offers[app]
            return post(app,paths[app]+'/occurrences',{'action':'claim','occurrence_id':item['occurrence_id'],
                'record_rev':item['record_rev'],'attempt_id':'quiet-attempt'})
        handed=quiet_claim(apps[0])
        self.assertEqual(handed.status_code,200,handed.text)
        self.assertLessEqual(datetime.fromisoformat(handed.json()['send_before']),
                             datetime.fromisoformat('2026-12-05T22:00:00+00:00'))
        set_clock('2026-12-05T22:00:00Z')
        for app in apps:
            response=post(app,paths[app]+'/occurrences',{'action':'poll'})
            self.assertEqual((response.status_code,response.json()['items']),(200,[]))
            blocked=quiet_claim(app)
            self.assertNotEqual(blocked.status_code,200,blocked.text)
            self.assertNotIn('quiet-'+app,blocked.text)
        set_clock('2026-12-06T07:59:59Z')
        response=post(apps[1],paths[apps[1]]+'/occurrences',{'action':'poll'})
        self.assertEqual((response.status_code,response.json()['items']),(200,[]))
        set_clock('2026-12-06T08:00:00Z')
        first_after=post(apps[0],paths[apps[0]]+'/occurrences',{'action':'poll'})
        self.assertEqual((first_after.status_code,first_after.json()['items']),(200,[]))
        response=post(apps[1],paths[apps[1]]+'/occurrences',{'action':'poll'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual([item['occurrence_id'] for item in response.json()['items']],
                         [quiet_offers[apps[1]]['occurrence_id']])
        handed=quiet_claim(apps[1])
        self.assertEqual(handed.status_code,200,handed.text)
        self.assertEqual(handed.json()['content'],'quiet-'+apps[1])

    def _run_branch(self, psycopg, dsn, client, branch, steps):
        app = 'walk-' + branch.replace('_', '-')
        zone = 'Asia/Novosibirsk'
        def policy(end):
            return {'mode': 'standard', 'reminders': {'create': True, 'dispatch': True, 'channels': ['telegram'],
                    'quiet_hours': {'zone': zone, 'start': '22:00', 'end': end}}}
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE walkthrough_clock.instant SET value='2026-12-04T23:57:59+07:00'")
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'timezone': zone,
                    'allowed_memory_policies': ['standard', 'reminders', 'read-previous', 'quiet-until-10'],
                    'memory_policies': {'reminders': policy('08:00'), 'quiet-until-10': policy('10:00')}},
                'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                    'permissions': ['session.open', 'event.write', 'memory.write_explicit', 'memory.search', 'memory.context',
                                    'owner.manage', 'product.policy', 'product.dispatch'], 'tenants': ['studio']}})
            for persona in ('mira', 'literary'):
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': persona, 'relation': 'pair-' + persona, 'channel': 'telegram', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u7'}]})
        headers = {'Authorization': 'Bearer ' + app}
        def post(path, body, key=None):
            return client.post('/v1' + path, json=body,
                headers=headers | ({'Idempotency-Key': key} if key else {}))
        opened = post('/sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
                      'channel': 'telegram', 'audience': 'private'}}, 'open')
        self.assertEqual(opened.status_code, 200, opened.text)
        current = opened.json()
        sessions = {'s1': current['session_id']}
        path = '/sessions/' + sessions['s1']
        configured = post(path + '/commands', {'op': 'set_policy', 'policy_ref': 'reminders',
                                               'if_version': current['stamp']['version']}, 'policy')
        self.assertEqual(configured.status_code, 200, configured.text)
        write_ref = configured.json()['write_ref']
        version = configured.json()['stamp']['version']
        translations = {'grant1': write_ref}
        prefix_version = None
        receipt_by_example = {}
        occurrence = None

        def replace(value):
            if isinstance(value, str):
                return translations.get(value, value)
            if isinstance(value, list):
                return [replace(item) for item in value]
            if isinstance(value, dict):
                return {key: replace(item) for key, item in value.items()}
            return value

        for index, step in enumerate(FLOW['prefix'] + steps):
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE walkthrough_clock.instant SET value=%s', (step['server_now'],))
            name, operation = step['input'], step['op']
            body = replace(deepcopy(EXAMPLES[name]))
            if name in ('ShortToday', 'AskReminder', 'LateCancellation'):
                inline = body['basis']['inline']
                stamp = configured.json()['stamp']
                event = {'write_ref': write_ref, 'policy_epoch': stamp['policy_epoch'],
                         'branch_rev': stamp['branch_rev'], 'event': {'meta': {
                             'event_id': 'event-' + name, 'source_id': inline['id'], 'source_rev': inline['rev'],
                             'turn_id': 'turn-' + name, 'role': 'user', 'speaker': inline['speaker'],
                             'origin': inline['origin'], 'at': inline['at'], 'modality': inline['modality'],
                             'source_zone': inline['source_zone']},
                             'data': {'kind': 'message', 'stage': 'final_input', 'text': inline['text']}}}
                written = post(path + '/events', event, 'event-' + name)
                self.assertEqual(written.status_code, 200, (branch, name, written.text))
                source = written.json()['source']
                translations[inline['id']] = source['id']
                body['basis'] = {'refs': [source]}
                version = written.json()['stamp']['version']
            if 'if_version' in body:
                body['if_version'] = version
            if 'min_version' in body:
                body['min_version'] = version
            if body.get('view', {}).get('mode') == 'changes':
                body['view']['since_version'] = prefix_version
            if operation == 'openSession':
                body['select']['channel'] = 'telegram'
                response = post('/sessions', body, 'step-' + str(index))
                if response.status_code == 200:
                    sessions['s3'] = response.json()['session_id']
            else:
                sid = sessions[step.get('session', 's1')]
                endpoint = {'applyCommand': 'commands', 'prepareContext': 'context',
                            'manageOccurrence': 'occurrences', 'recallSources': 'recall'}[operation]
                response = post('/sessions/' + sid + '/' + endpoint, body,
                    'step-' + str(index) if operation == 'applyCommand' else None)
            expected = step.get('status', 200)
            self.assertEqual(response.status_code, expected, (branch, name, response.text))
            actual = response.json()
            example = EXAMPLES[step['output']]
            if expected != 200:
                self.assertEqual(actual.get('code'), example.get('code'), (branch, name, actual))
                continue
            if 'state' in example:
                self.assertEqual(actual.get('state'), example['state'], (branch, name, actual))
            if 'clock' in example:
                self.assertEqual(datetime.fromisoformat(actual['clock']['as_of']),
                                 datetime.fromisoformat(step['server_now']), (branch, name, actual))
                expected_contact = example['clock'].get('previous_contact_at')
                actual_contact = actual['clock'].get('previous_contact_at')
                self.assertEqual(datetime.fromisoformat(actual_contact) if actual_contact else None,
                                 datetime.fromisoformat(expected_contact) if expected_contact else None,
                                 (branch, name, actual))
            if 'items' in example:
                self.assertEqual(len(actual.get('items', [])), len(example['items']), (branch, name, actual))
                for observed, expected_item in zip(actual.get('items', []), example['items']):
                    self.assertEqual(datetime.fromisoformat(observed['due_at']),
                                     datetime.fromisoformat(expected_item['due_at']), (branch, name, actual))
                    self.assertEqual(datetime.fromisoformat(observed['deliver_before']),
                                     datetime.fromisoformat(expected_item['deliver_before']), (branch, name, actual))
            if 'hits' in example and not example['hits']:
                self.assertEqual(actual.get('hits'), [], (branch, name, actual))
            if operation == 'applyCommand':
                version = actual['stamp']['version']
                receipt_by_example[name] = actual
                if 'write_ref' in actual:
                    translations['grant1'] = actual['write_ref']
                sample = EXAMPLES[step['output']]
                for key in ('record_id',):
                    if key in sample and key in actual:
                        translations[sample[key]] = actual[key]
                if 'source' in sample and 'source' in actual:
                    translations[sample['source']['id']] = actual['source']['id']
                if name == 'AskReminder':
                    prefix_version = version
                    occurrence = occurrence_id((app, 'studio', 'u7', 'mira'), actual['record_id'],
                                               datetime.fromisoformat('2026-12-05T09:00:00+07:00'))
                    translations['occ-notes-1'] = occurrence
            if operation == 'prepareContext' and 'packet_id' in example:
                translations[example['packet_id']] = actual['packet_id']
            if name == 'BeforeMidnight':
                selected = [b for b in actual['blocks'] if b.get('record_id') == receipt_by_example['ShortToday']['record_id']]
                self.assertEqual([b['use'] for b in selected], ['apply_silently'], (branch, actual))
            elif name in ('AtMidnight', 'AfterMidnight'):
                self.assertFalse(any(b.get('record_id') == receipt_by_example['ShortToday']['record_id']
                                     for b in actual['blocks']), (branch, name, actual))
            elif name in ('OutcomeUnknown', 'NowCorrected', 'ThenCorrected', 'ThenKnown'):
                expected_time = {'OutcomeUnknown': 'outcome_unknown', 'NowCorrected': 'cancelled',
                                 'ThenCorrected': 'cancelled', 'ThenKnown': 'planned'}[name]
                selected = [b for b in actual['blocks'] if b.get('record_id') == receipt_by_example['Audition']['record_id']]
                self.assertEqual([b['time']['status'] for b in selected], [expected_time], (branch, name, actual))
            elif name == 'Take' and expected == 200:
                self.assertEqual(actual['content'], 'Проверить ноты')
                self.assertLessEqual(datetime.fromisoformat(actual['send_before']),
                                     datetime.fromisoformat(actual['item']['deliver_before']))
            elif name in ('EventsOnFifth', 'SinceLastContact', 'KnowledgeOnly'):
                expected_rev, expected_time = ((1, 'planned') if name == 'KnowledgeOnly' else (2, 'cancelled'))
                hits = [h for h in actual['hits'] if h.get('record_id') == receipt_by_example['Audition']['record_id']]
                self.assertEqual([(h['record_rev'], h['time']['status']) for h in hits],
                                 [(expected_rev, expected_time)], (branch, name, actual))
            elif name == 'DuePoll' and step['output'] == 'MovedDuePage':
                self.assertNotEqual(actual['items'][0]['occurrence_id'], occurrence)
                self.assertEqual(actual['items'][0]['record_rev'], 2)
