from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class EventConditionsTest(unittest.TestCase):
    def test_unbound_condition_is_searchable_without_inventing_event_time(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        name = 'unbound-condition-search'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':name, 'config_revision':1, 'config':{'memory_mode':'standard'},
                'tenants':['studio'], 'credential':{'sha256':hashlib.sha256(name.encode()).hexdigest(),
                'principal':'backend', 'permissions':['session.open','memory.write_explicit','memory.search','owner.manage'],
                'tenants':['studio']}})
            register_contact(db, {'app_id':name,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers = {'Authorization':'Bearer '+name}
        def post(path, body, key=None):
            return client.post('/v1/'+path, json=body, headers=headers |
                               ({'Idempotency-Key':key} if key else {}))
        opened=post('sessions', {'client_session':'chat','select':{'user':'u','persona':'p',
                    'channel':'web','audience':'private'}}, 'open')
        self.assertEqual(opened.status_code,200,opened.text)
        session=opened.json(); sid=session['session_id']
        now=datetime.now(timezone.utc)
        saved=post('sessions/'+sid+'/commands', {'op':'remember','area':'relation',
            'write_ref':session['write_ref'], 'fact':{'field':'project','value':'travel',
            'kind':'reported_plan','when':{'precision':'after_event'}},
            'basis':{'inline':{'id':'plan','rev':1,'speaker':'u','origin':'form','at':now.isoformat(),
                               'modality':'text','text':'Travel after the exam'}}}, 'plan')
        self.assertEqual(saved.status_code,200,saved.text)
        query={'lookup':{'query':'travel'},'purpose':'direct_answer',
               'filters':{'kinds':['reported_plan']}}
        live=post('sessions/'+sid+'/recall',query)
        self.assertEqual(live.status_code,200,live.text)
        self.assertEqual([(h['record_id'],h['time']['status']) for h in live.json()['hits']],
                         [(saved.json()['record_id'],'unresolved')])
        with psycopg.connect(dsn) as db:
            known_at=db.execute('SELECT clock_timestamp()').fetchone()[0]
        historical=post('sessions/'+sid+'/recall',query | {'view':{'mode':'known','known_at':known_at.isoformat()}})
        self.assertEqual(historical.status_code,200,historical.text)
        self.assertEqual([(h['record_id'],h['time']['status']) for h in historical.json()['hits']],
                         [(saved.json()['record_id'],'unresolved')])
        for view in ({'mode':'at','valid_at':now.isoformat()},
                     {'mode':'between','from':(now-timedelta(days=1)).isoformat(),
                      'before':(now+timedelta(days=1)).isoformat()}):
            response=post('sessions/'+sid+'/recall',query | {'view':view})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['hits'],[])
        forgotten=post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':saved.json()['stamp']['version'],'target':{'record_id':saved.json()['record_id']}},'forget')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        self.assertEqual(post('sessions/'+sid+'/recall',query).json()['hits'],[])
        self.assertEqual(post('sessions/'+sid+'/recall',query | {'view':{
            'mode':'known','known_at':known_at.isoformat()}}).json()['hits'],[])

    def test_due_reminder_stops_when_its_event_occurs(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        name='reminder-event-condition'
        now=datetime.now(timezone.utc)
        quiet=(now.hour+12)%24
        config={'memory_mode':'standard','allowed_memory_policies':['standard','reminders'],
                'memory_policies':{'reminders':{'mode':'standard','reminders':{'create':True,'dispatch':True,
                    'channels':['web'],'quiet_hours':{'zone':'UTC','start':f'{quiet:02}:00',
                                                       'end':f'{(quiet+1)%24:02}:00'}}}}}
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':name,'config_revision':1,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(name.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','memory.write_explicit','memory.search','owner.manage','product.policy',
                                   'product.dispatch'],'tenants':['studio']}})
            register_contact(db,{'app_id':name,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            app=create_app()
        client=TestClient(app)
        def post(path,body,key):
            result=client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+name,'Idempotency-Key':key})
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        session=post('sessions',{'client_session':'chat','select':{'user':'u','persona':'p',
            'channel':'web','audience':'private'}},'open')
        sid=session['session_id']
        policy=post('sessions/'+sid+'/commands',{'op':'set_policy','policy_ref':'reminders','if_version':0},'policy')
        ref=policy['write_ref']
        def basis(source,text):
            return {'inline':{'id':source,'rev':1,'speaker':'u','origin':'form',
                              'at':now.isoformat(),'modality':'text','text':text}}
        plan_fact={'field':'exam','value':'exam','kind':'reported_plan','outcome':'planned',
                   'when':{'precision':'instant','at':(now-timedelta(seconds=5)).isoformat()}}
        plan=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':ref,
            'fact':plan_fact,'basis':basis('plan','Exam is planned')},'plan')
        reminder={'field':'reminder','kind':'reminder_request','value':'Prepare notes','outcome':'planned',
                  'when':{'precision':'instant','at':(now-timedelta(seconds=10)).isoformat(),'zone':'UTC'},
                  'deliver_before':(now+timedelta(minutes=5)).isoformat(),'until_event':plan['source']}
        saved=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':ref,
            'fact':reminder,'basis':basis('reminder','Remind me until the exam')},'reminder')
        occurrence_path='sessions/'+sid+'/occurrences'
        def candidates():
            return post(occurrence_path,{'action':'poll'},'poll')['items']
        before=candidates()
        self.assertEqual(len(before),1)
        issued=post(occurrence_path,{'action':'claim','occurrence_id':before[0]['occurrence_id'],
            'record_rev':saved['record_rev'],'attempt_id':'event-attempt'},'claim')
        self.assertEqual(issued['content'],'Prepare notes')
        occurred=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':ref,
            'if_version':saved['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'occurred'},
            'basis':basis('occurred','Exam happened')},'occurred')
        self.assertEqual(candidates(),[])
        for outcome in ('unknown','not_sent'):
            rejected=client.post('/v1/'+occurrence_path,headers={'Authorization':'Bearer '+name},json={
                'action':'ack','occurrence_id':before[0]['occurrence_id'],'attempt_id':'event-attempt','outcome':outcome})
            self.assertEqual(rejected.status_code,409,rejected.text)
        result=post(occurrence_path,{'action':'ack','occurrence_id':before[0]['occurrence_id'],
            'attempt_id':'event-attempt','outcome':'not_sent','channel_receipt':'channel-receipt'},'ack')
        self.assertEqual(result['state'],'not_sent')
        unknown=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':ref,
            'if_version':occurred['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'unknown'},
            'basis':basis('unknown','Exam outcome is unknown')},'unknown')
        self.assertEqual(candidates(),[])
        restored=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':ref,
            'if_version':unknown['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact,'basis':basis('restored','Exam is planned again')},'restored')
        self.assertEqual(len(candidates()),1)
        post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':restored['stamp']['version'],'target':{'record_id':plan['record_id']}},'forget')
        self.assertEqual(candidates(),[])

    def test_confirmed_event_changes_rules_and_historical_slices(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        name = 'event-conditions'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db, {'app_id':name,'config_revision':1,'config':{'memory_mode':'standard'},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(name.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','memory.write_explicit','memory.search','memory.context','owner.read',
                                   'owner.manage'],'tenants':['studio']}})
            register_contact(db, {'app_id':name,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(path,body,key=None):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+name} |
                               ({'Idempotency-Key':key} if key else {}))
        opened=post('sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
            'channel':'web','audience':'private'}},'open').json()
        sid=opened['session_id']
        now=datetime.now(timezone.utc)
        occurred=now-timedelta(seconds=10)
        def basis(source,text,at=None):
            return {'inline':{'id':source,'rev':1,'speaker':'u7','origin':'form',
                              'at':(at or now-timedelta(seconds=30)).isoformat(),
                              'modality':'text','text':text}}
        def command(fact,source,text,key):
            result=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
                'fact':fact,'basis':basis(source,text)},key)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        plan_fact={'field':'exam','value':'экзамен','kind':'reported_plan','outcome':'planned',
                   'when':{'precision':'instant','at':occurred.isoformat()}}
        plan=command(plan_fact,'plan','Экзамен запланирован','plan')
        until=command({'field':'length','value':'short','kind':'stated_preference',
                       'until_event':plan['source']},'until','До экзамена кратко','until')
        after=command({'field':'address','value':'formal','kind':'stated_preference',
                       'when':{'precision':'after_event','trigger':plan['source']}},
                      'after','После экзамена формально','after')
        with psycopg.connect(dsn) as db:
            known_before=db.execute('SELECT clock_timestamp()').fetchone()[0]
        def context():
            response=post('sessions/'+sid+'/context',{'purpose':'direct_answer',
                'budget':{'tokens':2048,'encoding':'o200k_base'}})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()
        before=context()
        self.assertIn('short',before['rendered'])
        self.assertNotIn('formal',before['rendered'])
        corrected=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
            'if_version':after['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'occurred'},
            'basis':basis('occurred','Экзамен состоялся',now)},'occurred')
        self.assertEqual(corrected.status_code,200,corrected.text)
        def changes(query,since):
            response=post('sessions/'+sid+'/recall',{'lookup':{'query':query},'purpose':'direct_answer',
                'view':{'mode':'changes','since_version':since}})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['hits']
        changed_until=changes('кратко',after['stamp']['version'])
        changed_after=changes('формально',after['stamp']['version'])
        self.assertEqual([(h['record_id'],h['time']['status']) for h in changed_until],
                         [(until['record_id'],'expired')])
        self.assertEqual([(h['record_id'],h['time']['status']) for h in changed_after],
                         [(after['record_id'],'active')])
        self.assertFalse(changes('формально',corrected.json()['stamp']['version']))
        query={'lookup':{'query':'экзамен'},'purpose':'direct_answer','limit':1,
               'view':{'mode':'changes','since_version':after['stamp']['version']}}
        seen=[]
        for _ in range(4):
            page=post('sessions/'+sid+'/recall',query)
            self.assertEqual(page.status_code,200,page.text)
            seen.extend(hit['record_id'] for hit in page.json()['hits'])
            cursor=page.json().get('next_cursor')
            if not cursor:
                break
            query['view']['cursor']=cursor
        self.assertCountEqual(seen,[plan['record_id'],until['record_id'],after['record_id']])
        active=context()
        self.assertNotIn('short',active['rendered'])
        self.assertIn('formal',active['rendered'])
        def known_rule(query, cutoff):
            response=post('sessions/'+sid+'/recall',{'lookup':{'query':query},'purpose':'direct_answer',
                'view':{'mode':'known','known_at':cutoff.isoformat()}})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['hits']
        # A knowledge-only query reports known rules even if their condition
        # has not started yet or has since expired; it does not activate them.
        self.assertEqual([(hit['record_id'],hit['time']['status']) for hit in known_rule('formal',known_before)],
                         [(after['record_id'],'planned')])
        historical_packet=post('sessions/'+sid+'/context',{'query':'formal','purpose':'direct_answer',
            'view':{'mode':'known','known_at':known_before.isoformat()},
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(historical_packet.status_code,200,historical_packet.text)
        self.assertTrue(any(block.get('record_id')==after['record_id'] and
                            block.get('time',{}).get('status')=='planned' and block['use']=='on_request'
                            for block in historical_packet.json()['blocks']),historical_packet.text)
        self.assertEqual([(hit['record_id'],hit['time']['status']) for hit in known_rule('short',known_before)],
                         [(until['record_id'],'active')])
        wrong_kind=post('sessions/'+sid+'/recall',{'lookup':{'query':'кратко'},'purpose':'direct_answer',
            'filters':{'kinds':['reported_plan']},'view':{'mode':'known','known_at':known_before.isoformat()}})
        self.assertEqual(wrong_kind.status_code,200,wrong_kind.text)
        self.assertEqual(wrong_kind.json()['hits'],[])
        matching_kind=post('sessions/'+sid+'/recall',{'lookup':{'query':'кратко'},'purpose':'direct_answer',
            'filters':{'kinds':['stated_preference']},'view':{'mode':'known','known_at':known_before.isoformat()}})
        self.assertEqual(matching_kind.status_code,200,matching_kind.text)
        self.assertEqual([h['record_id'] for h in matching_kind.json()['hits']],[until['record_id']])
        legacy_kind=post('sessions/'+sid+'/recall',{'lookup':{'query':'кратко'},'purpose':'direct_answer',
            'filters':{'kinds':['stated_preference'],'known_at':known_before.isoformat()}})
        self.assertEqual(legacy_kind.status_code,200,legacy_kind.text)
        self.assertEqual([h['record_id'] for h in legacy_kind.json()['hits']],[until['record_id']])
        by_reference=post('sessions/'+sid+'/recall',{'lookup':{'by_refs':[until['source']]},
            'purpose':'direct_answer','filters':{'kinds':['stated_preference']},
            'view':{'mode':'known','known_at':known_before.isoformat()}})
        self.assertEqual(by_reference.status_code,200,by_reference.text)
        self.assertEqual([h['record_id'] for h in by_reference.json()['hits']],[until['record_id']])
        with psycopg.connect(dsn) as db:
            known_after=db.execute('SELECT clock_timestamp()').fetchone()[0]
        self.assertEqual([(hit['record_id'],hit['time']['status']) for hit in known_rule('short',known_after)],
                         [(until['record_id'],'expired')])
        def search(query,valid,known=None):
            view={'mode':'at','valid_at':valid.isoformat()}
            if known:
                view['known_at']=known.isoformat()
            response=post('sessions/'+sid+'/recall',{'lookup':{'query':query},'purpose':'direct_answer','view':view})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['hits']
        self.assertTrue(search('кратко',occurred-timedelta(seconds=1)))
        self.assertFalse(search('кратко',occurred+timedelta(seconds=1)))
        self.assertFalse(search('формально',occurred-timedelta(seconds=1)))
        self.assertTrue(search('формально',occurred+timedelta(seconds=1)))
        self.assertFalse(search('формально',occurred+timedelta(seconds=1),known_before))
        self.assertTrue(search('кратко',occurred+timedelta(seconds=1),known_before))
        def between(lower,upper):
            response=post('sessions/'+sid+'/recall',{'lookup':{'query':'кратко'},'purpose':'direct_answer',
                'view':{'mode':'between','from':lower.isoformat(),'before':upper.isoformat()}})
            self.assertEqual(response.status_code,200,response.text)
            return [item['record_id'] for item in response.json()['hits']]
        first_basis=now-timedelta(seconds=30)
        self.assertNotIn(until['record_id'],between(first_basis-timedelta(seconds=10),first_basis))
        self.assertIn(until['record_id'],between(first_basis,occurred))
        self.assertNotIn(until['record_id'],between(occurred,now))
        uncertain=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
            'if_version':corrected.json()['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'unknown'},
            'basis':basis('uncertain','Неизвестно, состоялся ли экзамен',now)},'uncertain')
        self.assertEqual(uncertain.status_code,200,uncertain.text)
        blocked=post('sessions/'+sid+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(blocked.status_code,503,blocked.text)
        first_deny=post('sessions/'+sid+'/commands',{'op':'set_mention','area':'relation',
            'if_version':uncertain.json()['stamp']['version'],'record_id':until['record_id'],
            'initiative':'deny'},'deny-until')
        self.assertEqual(first_deny.status_code,200,first_deny.text)
        second_deny=post('sessions/'+sid+'/commands',{'op':'set_mention','area':'relation',
            'if_version':first_deny.json()['stamp']['version'],'record_id':after['record_id'],
            'initiative':'deny'},'deny-after')
        self.assertEqual(second_deny.status_code,200,second_deny.text)
        with psycopg.connect(dsn) as db:
            # Reproduce rows written before migration 0036 and run the repair.
            targets = db.execute('''SELECT record_id,condition_kind,target_record_id
                FROM memory_event_condition_targets WHERE (record_id,record_rev) IN ((%s,%s),(%s,%s))
                ORDER BY record_id''', (until['record_id'],first_deny.json()['record_rev'],
                after['record_id'],second_deny.json()['record_rev'])).fetchall()
            self.assertEqual(len(targets),2)
            db.execute('''DELETE FROM memory_event_condition_targets WHERE (record_id,record_rev)
                IN ((%s,%s),(%s,%s))''', (until['record_id'],first_deny.json()['record_rev'],
                after['record_id'],second_deny.json()['record_rev']))
            migration = Path('services/memory/migrations/0036_mention_condition_targets.sql').read_text()
            db.execute(migration)
            repaired_targets = db.execute('''SELECT record_id,condition_kind,target_record_id
                FROM memory_event_condition_targets WHERE (record_id,record_rev) IN ((%s,%s),(%s,%s))
                ORDER BY record_id''', (until['record_id'],first_deny.json()['record_rev'],
                after['record_id'],second_deny.json()['record_rev'])).fetchall()
            self.assertEqual(repaired_targets,targets)
        initiative=post('sessions/'+sid+'/context',{'purpose':'initiative',
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(initiative.status_code,200,initiative.text)
        self.assertFalse(any(b.get('record_id') in (until['record_id'],after['record_id'])
                             for b in initiative.json()['blocks']),initiative.text)
        still_blocked=post('sessions/'+sid+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(still_blocked.status_code,503,still_blocked.text)
        day=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
            'if_version':second_deny.json()['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'occurred',
                'when':{'precision':'day','date':now.date().isoformat(),'zone':'UTC'}},
            'basis':basis('occurred-day','Экзамен состоялся сегодня',now)},'occurred-day')
        self.assertEqual(day.status_code,200,day.text)
        unknown_in_day=post('sessions/'+sid+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(unknown_in_day.status_code,503,unknown_in_day.text)
        self.assertFalse(search('формально',now))
        self.assertFalse(search('кратко',now))
        tomorrow=datetime.combine(now.date()+timedelta(days=1),datetime.min.time(),timezone.utc)
        self.assertTrue(search('формально',tomorrow))
        self.assertFalse(search('кратко',tomorrow))
        across=post('sessions/'+sid+'/recall',{'lookup':{'query':'формально'},'purpose':'direct_answer',
            'view':{'mode':'between','from':(now-timedelta(minutes=1)).isoformat(),
                    'before':(tomorrow+timedelta(hours=1)).isoformat()}})
        self.assertEqual(across.status_code,200,across.text)
        self.assertEqual(across.json()['hits'][0]['time']['status'],'unresolved')
        # Samoa skipped this entire civil day when its UTC offset changed.
        # An apparently confirmed event on that date has no real interval and
        # must not decide either dependent preference.
        skipped=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
            'if_version':day.json()['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'occurred',
                'when':{'precision':'day','date':'2011-12-30','zone':'Pacific/Apia'}},
            'basis':basis('skipped-day','Дата события требует уточнения',now)},'skipped-day')
        self.assertEqual(skipped.status_code,200,skipped.text)
        unresolved=post('sessions/'+sid+'/context',{'purpose':'direct_answer',
            'budget':{'tokens':2048,'encoding':'o200k_base'}})
        self.assertEqual(unresolved.status_code,503,unresolved.text)
        self.assertFalse(search('формально',now))
        self.assertFalse(search('кратко',now))
        restored=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
            'if_version':skipped.json()['stamp']['version'],'record_id':plan['record_id'],
            'fact':plan_fact | {'kind':'reported_event','outcome':'occurred'},
            'basis':basis('confirmed-again','Экзамен всё же состоялся',now)},'restored')
        self.assertEqual(restored.status_code,200,restored.text)
        self.assertIn('formal',context()['rendered'])
        duplicate=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
            'fact':plan_fact | {'field':'other_exam'},'basis':{'refs':[plan['source']]}},'duplicate-event')
        self.assertEqual(duplicate.status_code,200,duplicate.text)
        ambiguous=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
            'fact':{'field':'length','kind':'stated_preference','value':'detailed','until_event':plan['source']},
            'basis':basis('ambiguous','До экзамена подробно')},'ambiguous')
        self.assertEqual((ambiguous.status_code,ambiguous.json()['code']),(422,'time_ambiguous'))
        forgotten=post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':duplicate.json()['stamp']['version'],'target':{'record_id':plan['record_id']}},'forget')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        self.assertNotIn('formal',context()['rendered'])
        self.assertFalse(changes('формально',after['stamp']['version']))
        self.assertFalse(search('формально',occurred+timedelta(seconds=1),known_before))
        self.assertEqual(known_rule('formal',known_before),[])
        # The old condition is no longer disclosed, but its owner can replace
        # the rule by ID from the original receipt with fresh, independent
        # evidence.  The forgotten event must not reappear in any old slice.
        listing=client.get('/v1/sessions/'+sid+'/records',
                           headers={'Authorization':'Bearer '+name})
        self.assertEqual(listing.status_code,200,listing.text)
        self.assertNotIn(after['record_id'],[item['record_id'] for item in listing.json()['items']])
        repaired=post('sessions/'+sid+'/commands',{'op':'revise','area':'relation',
            'write_ref':opened['write_ref'],'if_version':forgotten.json()['stamp']['version'],
            'record_id':after['record_id'],
            'fact':{'field':'address','value':'casual','kind':'stated_preference'},
            'basis':basis('fresh-rule','Теперь обращайся на ты',now)},'repair-rule')
        self.assertEqual(repaired.status_code,200,repaired.text)
        self.assertEqual(repaired.json()['record_id'],after['record_id'])
        self.assertEqual(repaired.json()['record_rev'],second_deny.json()['record_rev']+1)
        self.assertIn('casual',context()['rendered'])
        self.assertNotIn('formal',context()['rendered'])
        self.assertFalse(search('формально',occurred+timedelta(seconds=1),known_before))
        self.assertEqual(post('sessions/'+sid+'/commands',{'op':'revise','area':'relation',
            'write_ref':opened['write_ref'],'if_version':forgotten.json()['stamp']['version'],
            'record_id':after['record_id'],
            'fact':{'field':'address','value':'casual','kind':'stated_preference'},
            'basis':basis('fresh-rule','Теперь обращайся на ты',now)},'repair-rule').json(),repaired.json())
        too_late=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation',
            'write_ref':opened['write_ref'],'fact':{'field':'length','kind':'stated_preference',
                'value':'rarely','effective_until':occurred.isoformat()},
            'basis':basis('too-late','Отвечай редко',now)},'too-late')
        self.assertEqual(too_late.status_code,200,too_late.text)
        spanning=post('sessions/'+sid+'/recall',{'lookup':{'query':'rarely'},'purpose':'direct_answer',
            'view':{'mode':'between','from':(occurred-timedelta(seconds=10)).isoformat(),
                    'before':(now+timedelta(seconds=10)).isoformat()}})
        self.assertEqual(spanning.status_code,200,spanning.text)
        self.assertNotIn(too_late.json()['record_id'],[hit['record_id'] for hit in spanning.json()['hits']])
