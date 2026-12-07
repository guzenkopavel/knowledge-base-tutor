"""Network-level smoke test; the full AC suite remains a separate gate."""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'


def request(token, path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-' + token}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(BASE + path, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def accepted(token, path, body, key):
    status, result = request(token, path, body, key)
    assert status == 200, (status, result)
    return result


opened = {}
for app in ('a', 'b'):
    opened[app] = accepted(app, '/sessions', {'client_session': 'network-flow',
        'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'open')
sid, other = opened['a']['session_id'], opened['b']['session_id']
now = datetime.now(timezone.utc).isoformat()


def event(source, text):
    return {'event': {'meta': {'event_id': source, 'turn_id': 't1', 'source_id': source, 'source_rev': 1,
        'speaker': 'u7', 'role': 'user', 'origin': 'conversation', 'at': now, 'modality': 'text'},
        'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}, 'write_ref': opened['a']['write_ref'],
        'policy_epoch': opened['a']['stamp']['policy_epoch'], 'branch_rev': opened['a']['stamp']['branch_rev']}


primary = accepted('a', '/sessions/' + sid + '/events', event('interest', 'Я играю на гитаре'), 'event-1')
independent = accepted('a', '/sessions/' + sid + '/events', event('meeting', 'Встреча в субботу'), 'event-2')
status, failure = request('b', '/sessions/' + other + '/events', event('interest', 'чужой ввод'), 'blocked')
assert status == 403 and failure['code'] == 'memory_disabled', (status, failure)
record = accepted('a', '/sessions/' + sid + '/commands', {'op': 'remember', 'area': 'relation',
    'write_ref': opened['a']['write_ref'], 'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'гитара'},
    'basis': {'refs': [primary['source']]}}, 'remember')
before_fix = datetime.now(timezone.utc).isoformat()
corrected = accepted('a', '/sessions/' + sid + '/commands', {'op': 'revise', 'area': 'relation',
    'if_version': record['stamp']['version'], 'record_id': record['record_id'], 'write_ref': opened['a']['write_ref'],
    'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'пианино'}, 'basis': {'inline': {
        'id': 'correction', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
        'modality': 'text', 'text': 'Теперь я играю на пианино'}}}, 'revise')
mixed_changes={'lookup':{'by_refs':[independent['source'],corrected['source']]},'purpose':'direct_answer','limit':1,
               'view':{'mode':'changes','since_version':primary['stamp']['version']}}
status,mixed_first=request('a','/sessions/'+sid+'/recall',mixed_changes)
assert status==200 and mixed_first['hits'][0]['text']=='Встреча в субботу' and mixed_first['next_cursor'], (status,mixed_first)
mixed_next=mixed_changes | {'view':mixed_changes['view'] | {'cursor':mixed_first['next_cursor']}}
status,mixed_second=request('a','/sessions/'+sid+'/recall',mixed_next)
assert status==200 and mixed_second['hits'][0]['record_id']==record['record_id'] and mixed_second['next_cursor'] is None, (status,mixed_second)
status,foreign_changes=request('b','/sessions/'+other+'/recall',mixed_changes |
    {'view':{'mode':'changes','since_version':0}})
assert status==200 and not foreign_changes['hits'], (status,foreign_changes)
message_changes={'purpose':'direct_answer','query':'суббота','turn_id':'changes-message-network',
                 'view':mixed_changes['view'],'budget':{'tokens':512,'encoding':'o200k_base'}}
status,message_packet=request('a','/sessions/'+sid+'/context',message_changes)
assert status==200 and 'Встреча в субботу' in message_packet['rendered'], (status,message_packet)
status, page = request('a', '/sessions/' + sid + '/records?min_version=' + str(corrected['stamp']['version']))
assert status == 200 and page['items'][0]['fact']['value'] == 'пианино', (status, page)
def query(token, session, text):
    return request(token, '/sessions/' + session + '/recall', {'lookup': {'query': text}, 'purpose': 'direct_answer'})

status, page = query('a', sid, 'гитара')
assert status == 200 and not page['hits'], (status, page)
historical = {'lookup': {'query':'гитара'}, 'purpose':'direct_answer',
              'view': {'mode':'known','known_at':before_fix}}
status, page = request('a','/sessions/' + sid + '/recall',historical)
assert status == 200 and [item['text'] for item in page['hits']] == ['гитара'], (status,page)
assert page['hits'][0]['evidence']['excerpt'] == 'Я играю на гитаре', page
history_context={'purpose':'direct_answer','query':'гитаре','view':historical['view'],
                 'turn_id':'history-network','budget':{'tokens':512,'encoding':'o200k_base'}}
status,history_packet=request('a','/sessions/'+sid+'/context',history_context)
assert status==200 and 'гитара' in history_packet['rendered'], (status,history_packet)
status,history_inputs=request('a','/sessions/'+sid+'/turn-inputs',
    {'turn_id':'history-network','packet_id':history_packet['packet_id']})
assert status==200 and any(x['value']=='гитара' for x in history_inputs['inputs']), (status,history_inputs)
status, page = query('a', sid, 'пианино')
assert status == 200 and [item['text'] for item in page['hits']] == ['Теперь я играю на пианино'], (status, page)
packet_request={'purpose':'direct_answer','query':'пианино','budget':{'tokens':512,'encoding':'o200k_base'},
                'min_version':corrected['stamp']['version'], 'turn_id':'turn-network'}
status,packet=request('a','/sessions/'+sid+'/context',packet_request)
assert status==200 and 'пианино' in packet['rendered'] and 'гитара' not in packet['rendered'], (status,packet)
assert packet['clock']['previous_contact_at'] == now, packet['clock']
assert 'пианино' not in packet['instructions'], packet
status,tail_packet=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':512,'encoding':'o200k_base'}})
assert status==200 and 'Встреча в субботу' in tail_packet['rendered'] and 'гитар' not in tail_packet['rendered'], (status,tail_packet)
anchor = packet['packet_id']
status,typed=request('a','/sessions/'+sid+'/turn-inputs',{'turn_id':'turn-network','packet_id':anchor})
assert status==200 and any(item['value']=='пианино' for item in typed['inputs']), (status,typed)
status,continued=request('a','/sessions/'+sid+'/context',packet_request | {'anchor_packet_id':anchor})
assert status==200 and continued['clock']==packet['clock'], (status,continued)
status,foreign=request('b','/sessions/'+other+'/turn-inputs',{'turn_id':'turn-network','packet_id':anchor})
assert status==409 and foreign['code']=='stale_context', (status,foreign)
status,old_ref=request('a','/sessions/'+sid+'/recall',{'lookup':{'by_refs':[primary['source']]},'purpose':'direct_answer'})
assert status==200 and not old_ref['hits'], (status,old_ref)
status,packet=request('a','/sessions/'+sid+'/context',packet_request | {'already_present':[corrected['source']]})
assert status==200 and 'пианино' in packet['rendered'], (status,packet)
status, page = query('b', other, 'пианино')
assert status == 200 and not page['hits'], (status, page)
forgotten = accepted('a', '/sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
    'if_version': corrected['stamp']['version'], 'target': {'record_id': record['record_id']}}, 'forget')
status,stale_history=request('a','/sessions/'+sid+'/turn-inputs',
    {'turn_id':'history-network','packet_id':history_packet['packet_id']})
assert status==409 and stale_history['code']=='stale_context', (status,stale_history)
status,history_after=request('a','/sessions/'+sid+'/context',history_context)
assert status==200 and 'гитара' not in history_after['rendered'], (status,history_after)
status,stale=request('a','/sessions/'+sid+'/turn-inputs',{'turn_id':'turn-network','packet_id':anchor})
assert status==409 and stale['code']=='stale_context', (status,stale)
status,stale=request('a','/sessions/'+sid+'/context',packet_request | {'anchor_packet_id':anchor})
assert status==409 and stale['code']=='stale_context', (status,stale)


def recall(token, session, refs):
    return request(token, '/sessions/' + session + '/recall', {'lookup': {'by_refs': refs}, 'purpose': 'direct_answer'})


status, page = query('a', sid, 'пианино')
assert status == 200 and not page['hits'], (status, page)
status, page = request('a','/sessions/' + sid + '/recall',historical)
assert status == 200 and not page['hits'], (status,page)
status,packet=request('a','/sessions/'+sid+'/context',packet_request)
assert status==200 and 'пианино' not in packet['rendered'] and 'гитара' not in packet['rendered'], (status,packet)
status, page = query('a', sid, 'суббота')
assert status == 200 and [item['text'] for item in page['hits']] == ['Встреча в субботу'], (status, page)
status, page = recall('a', sid, [primary['source'], corrected['source'], independent['source']])
assert status == 200 and [item['text'] for item in page['hits']] == ['Встреча в субботу'], (status, page)
status, page = recall('b', other, [independent['source']])
assert status == 200 and not page['hits'], (status, page)
status, page = request('a', '/sessions/' + sid + '/records?min_version=' + str(forgotten['stamp']['version']))
assert status == 200 and not page['items'], (status, page)
status, state = request('a', '/sessions/' + sid + '/state')
assert status == 200 and [row['event']['data']['text'] for row in state['tail']] == ['Встреча в субботу'], (status, state)
assert state['used_tokens'] > 0, state
plan = accepted('a','/sessions/'+sid+'/commands', {'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],
    'fact':{'field':'concert','value':'концерт запланирован','kind':'reported_plan','outcome':'planned',
            'when':{'precision':'day','date':'2026-12-05','zone':'Asia/Novosibirsk'}},
    'basis':{'inline':{'id':'concert-plan','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Концерт назначен на пятое'}}},'concert-plan')
before_cancel=datetime.now(timezone.utc).isoformat()
cancel = accepted('a','/sessions/'+sid+'/commands', {'op':'revise','area':'relation',
    'if_version':plan['stamp']['version'],'record_id':plan['record_id'],'write_ref':opened['a']['write_ref'],
    'fact':{'field':'concert','value':'концерт отменён','kind':'reported_plan','outcome':'cancelled',
            'when':{'precision':'day','date':'2026-12-05','zone':'Asia/Novosibirsk'}},
    'basis':{'inline':{'id':'concert-cancel','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Концерт пятого отменён'}}},'concert-cancel')
other_concert = accepted('a','/sessions/'+sid+'/commands', {'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'], 'fact':{'field':'concert2','value':'концерт оркестра','kind':'stated_fact'},
    'basis':{'inline':{'id':'other-concert','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Концерт оркестра'}}},'other-concert')
timed={'lookup':{'query':'концерт'},'purpose':'direct_answer','view':{'mode':'between',
       'from':'2026-12-04T17:00:00Z','before':'2026-12-05T17:00:00Z'}}
status,current=request('a','/sessions/'+sid+'/recall',timed)
assert status==200 and current['hits'][0]['time']['status']=='cancelled', (status,current)
status,past=request('a','/sessions/'+sid+'/recall',timed | {'view':timed['view'] | {'known_at':before_cancel}})
assert status==200,(status,past)
expected_plan_status=('planned' if datetime.fromisoformat(past['clock']['as_of'].replace('Z','+00:00')) < datetime(2026,12,5,17,tzinfo=timezone.utc)
                      else 'outcome_unknown')
assert past['hits'][0]['time']['status']==expected_plan_status, (status,past)
temporal_packet={'purpose':'direct_answer','query':'концерт','turn_id':'concert-history',
                 'budget':{'tokens':4096,'encoding':'o200k_base'},
                 'view':{'mode':'at','valid_at':'2026-12-05T12:00:00Z'}}
status,then=request('a','/sessions/'+sid+'/context',temporal_packet |
    {'view':temporal_packet['view'] | {'known_at':before_cancel}})
assert status==200 and [(b['record_rev'],b['time']['status']) for b in then['blocks']
                        if b.get('record_id')==plan['record_id']]==[(1,'planned')], (status,then)
status,corrected_then=request('a','/sessions/'+sid+'/context',temporal_packet)
assert status==200 and [(b['record_rev'],b['time']['status']) for b in corrected_then['blocks']
                        if b.get('record_id')==plan['record_id']]==[(2,'cancelled')], (status,corrected_then)
change_query={'lookup':{'query':'концерт'},'purpose':'direct_answer','limit':1,
              'view':{'mode':'changes','since_version':plan['stamp']['version']}}
status,updates=request('a','/sessions/'+sid+'/recall',change_query)
assert status==200 and updates['hits'][0]['record_rev']==2 and updates['next_cursor'], (status,updates)
next_query=change_query | {'view':change_query['view'] | {'cursor':updates['next_cursor']}}
status,next_page=request('a','/sessions/'+sid+'/recall',next_query)
assert status==200 and next_page['hits'][0]['record_id']==other_concert['record_id'] and next_page['next_cursor'] is None, (status,next_page)
change_context={'purpose':'direct_answer','query':'концерт','turn_id':'changes-network',
                'view':change_query['view'],'budget':{'tokens':1024,'encoding':'o200k_base'}}
status,change_packet=request('a','/sessions/'+sid+'/context',change_context)
assert status==200 and 'концерт отменён' in change_packet['rendered'], (status,change_packet)
status,change_inputs=request('a','/sessions/'+sid+'/turn-inputs',
    {'packet_id':change_packet['packet_id'],'turn_id':'changes-network'})
assert status==200 and any(i['value']=='концерт отменён' for i in change_inputs['inputs']), (status,change_inputs)
status,foreign=request('b','/sessions/'+other+'/recall',timed)
assert status==200 and not foreign['hits'], (status,foreign)
accepted('a','/sessions/'+sid+'/commands',{'op':'forget','area':'relation',
    'if_version':other_concert['stamp']['version'],'target':{'record_id':plan['record_id']}},'forget-concert')
status,stale_inputs=request('a','/sessions/'+sid+'/turn-inputs',
    {'packet_id':change_packet['packet_id'],'turn_id':'changes-network'})
assert status==409 and stale_inputs['code']=='stale_context', (status,stale_inputs)
status,after_changes=request('a','/sessions/'+sid+'/context',change_context)
assert status==200 and 'концерт отменён' not in after_changes['rendered'], (status,after_changes)
status,stale=request('a','/sessions/'+sid+'/recall',next_query)
assert status==409 and stale['code']=='stale_context', (status,stale)
status,past=request('a','/sessions/'+sid+'/recall',timed | {'view':timed['view'] | {'known_at':before_cancel}})
assert status==200 and not past['hits'], (status,past)
status,past_packet=request('a','/sessions/'+sid+'/context',temporal_packet |
    {'view':temporal_packet['view'] | {'known_at':before_cancel}})
assert status==200 and not any(b.get('record_id')==plan['record_id'] for b in past_packet['blocks']), (status,past_packet)
future_trip=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'], 'fact':{'field':'travel','kind':'reported_plan',
        'value':'поездка в Томск','outcome':'planned','when':{'precision':'day',
        'date':(datetime.now(timezone.utc).date()+timedelta(days=10)).isoformat(),'zone':'Asia/Novosibirsk'}},
    'basis':{'inline':{'id':'network-trip','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Я туда поеду'}}},'network-trip')
trip_cutoff=datetime.now(timezone.utc).isoformat()
changed_trip=accepted('a','/sessions/'+sid+'/commands',{'op':'revise','area':'relation',
    'write_ref':opened['a']['write_ref'],'if_version':future_trip['stamp']['version'],
    'record_id':future_trip['record_id'],'fact':{'field':'travel','kind':'reported_plan',
        'value':'поездка в Омск','outcome':'planned','when':{'precision':'day',
        'date':(datetime.now(timezone.utc).date()+timedelta(days=10)).isoformat(),'zone':'Asia/Novosibirsk'}},
    'basis':{'inline':{'id':'network-trip-change','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Я изменил место'}}},'network-trip-change')
trip_lookup={'lookup':{'query':'поездка'},'purpose':'direct_answer',
             'view':{'mode':'known','known_at':trip_cutoff}}
status,trip=request('a','/sessions/'+sid+'/recall',trip_lookup)
assert status==200 and [(x['record_id'],x['record_rev'],x['text']) for x in trip['hits']]==[
    (future_trip['record_id'],1,'поездка в Томск')], (status,trip)
status,foreign_trip=request('b','/sessions/'+other+'/recall',trip_lookup)
assert status==200 and not foreign_trip['hits'], (status,foreign_trip)
accepted('a','/sessions/'+sid+'/commands',{'op':'forget','area':'relation',
    'if_version':changed_trip['stamp']['version'],'target':{'record_id':future_trip['record_id']}},'forget-network-trip')
status,forgotten_trip=request('a','/sessions/'+sid+'/recall',trip_lookup)
assert status==200 and not forgotten_trip['hits'], (status,forgotten_trip)
event_plan=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],'fact':{'field':'test-event','kind':'reported_plan','value':'экзамен',
        'outcome':'planned','when':{'precision':'instant','at':now}},
    'basis':{'inline':{'id':'event-plan','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Экзамен запланирован'}}},'event-plan')
until_rule=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],'fact':{'field':'length','kind':'stated_preference','value':'short',
        'until_event':event_plan['source']},'basis':{'inline':{'id':'event-until','rev':1,'speaker':'u7',
        'origin':'form','at':now,'modality':'text','text':'До экзамена кратко'}}},'event-until')
after_rule=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],'fact':{'field':'address','kind':'stated_preference','value':'formal',
        'when':{'precision':'after_event','trigger':event_plan['source']}},
    'basis':{'inline':{'id':'event-after','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'После экзамена формально'}}},'event-after')
status,prior=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==200 and 'short' in prior['rendered'] and 'formal' not in prior['rendered'], (status,prior)
before_event_known=datetime.now(timezone.utc).isoformat()
confirmed_event=accepted('a','/sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['a']['write_ref'],
    'if_version':after_rule['stamp']['version'],'record_id':event_plan['record_id'],
    'fact':{'field':'test-event','kind':'reported_event','value':'экзамен','outcome':'occurred',
            'when':{'precision':'instant','at':now}},
    'basis':{'inline':{'id':'event-occurred','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Экзамен состоялся'}}},'event-occurred')
status,after_event=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==200 and 'short' not in after_event['rendered'] and 'formal' in after_event['rendered'], (status,after_event)
known_rule={'lookup':{'query':'formal'},'purpose':'direct_answer',
            'view':{'mode':'known','known_at':before_event_known}}
status,known_pending=request('a','/sessions/'+sid+'/recall',known_rule)
assert status==200 and [(h['record_id'],h['time']['status']) for h in known_pending['hits']]==[
    (after_rule['record_id'],'planned')], (status,known_pending)
status,known_foreign=request('b','/sessions/'+other+'/recall',known_rule)
assert status==200 and not known_foreign['hits'], (status,known_foreign)
typed_known=known_rule | {'lookup':{'query':'формально'},'filters':{'kinds':['stated_preference']}}
status,matching_known=request('a','/sessions/'+sid+'/recall',typed_known)
assert status==200 and [h['record_id'] for h in matching_known['hits']]==[after_rule['record_id']], (status,matching_known)
status,wrong_known=request('a','/sessions/'+sid+'/recall',typed_known | {'filters':{'kinds':['reported_plan']}})
assert status==200 and not wrong_known['hits'], (status,wrong_known)
for query,record_id,expected in [('кратко',until_rule['record_id'],'expired'),
                                 ('формально',after_rule['record_id'],'active')]:
    status,changed=request('a','/sessions/'+sid+'/recall',{'lookup':{'query':query},
        'purpose':'direct_answer','view':{'mode':'changes','since_version':after_rule['stamp']['version']}})
    assert status==200 and [(h['record_id'],h['time']['status']) for h in changed['hits']]==[(record_id,expected)], (status,changed)
wall=datetime.now(timezone.utc)
uncertain_event=accepted('a','/sessions/'+sid+'/commands',{'op':'revise','area':'relation',
    'write_ref':opened['a']['write_ref'],'if_version':confirmed_event['stamp']['version'],
    'record_id':event_plan['record_id'],'fact':{'field':'test-event','kind':'reported_event','value':'экзамен',
        'outcome':'occurred','when':{'precision':'range','from':(wall-timedelta(minutes=1)).isoformat(),
                                     'before':(wall+timedelta(minutes=1)).isoformat()}},
    'basis':{'inline':{'id':'event-range','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Экзамен состоялся примерно сейчас'}}},'event-range')
status,uncertain_context=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==503 and uncertain_context['code']=='unavailable', (status,uncertain_context)
deny_until=accepted('a','/sessions/'+sid+'/commands',{'op':'set_mention','area':'relation',
    'if_version':uncertain_event['stamp']['version'],'record_id':until_rule['record_id'],
    'initiative':'deny'},'network-deny-until')
deny_after=accepted('a','/sessions/'+sid+'/commands',{'op':'set_mention','area':'relation',
    'if_version':deny_until['stamp']['version'],'record_id':after_rule['record_id'],
    'initiative':'deny'},'network-deny-after')
status,initiative_context=request('a','/sessions/'+sid+'/context',{'purpose':'initiative',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==200 and not any(b.get('record_id') in (until_rule['record_id'],after_rule['record_id'])
                                for b in initiative_context['blocks']), (status,initiative_context)
status,uncertain_context=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==503 and uncertain_context['code']=='unavailable', (status,uncertain_context)
accepted('a','/sessions/'+sid+'/commands',{'op':'revise','area':'relation','write_ref':opened['a']['write_ref'],
    'if_version':deny_after['stamp']['version'],'record_id':event_plan['record_id'],
    'fact':{'field':'test-event','kind':'reported_event','value':'экзамен','outcome':'occurred',
            'when':{'precision':'instant','at':now}},
    'basis':{'inline':{'id':'event-exact-again','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Точное время экзамена подтверждено'}}},'event-exact-again')
weekday = ['MO','TU','WE','TH','FR','SA','SU']
tomorrow = weekday[(datetime.now(timezone.utc).weekday()+1)%7]
rule=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],'fact':{'field':'warmth','kind':'stated_preference','value':'warm',
        'when':{'precision':'weekly','weekday':tomorrow,'zone':'UTC'}},
    'basis':{'inline':{'id':'network-weekly','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Завтра общайся теплее'}}},'network-weekly')
status,weekly=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer',
    'budget':{'tokens':1024,'encoding':'o200k_base'}})
assert status==200 and rule['record_id'] not in [b.get('record_id') for b in weekly['blocks']], (status,weekly)
accepted('a','/sessions/'+sid+'/commands',{'op':'forget','area':'relation',
    'if_version':rule['stamp']['version'],'target':{'record_id':rule['record_id']}},'forget-network-weekly')
status,state_before_bulk=request('a','/sessions/'+sid+'/state')
assert status==200, (status,state_before_bulk)
barrier=state_before_bulk['stamp']['version']
bulk=[]
for n in range(129):
    bulk.append(accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
        'write_ref':opened['a']['write_ref'],'fact':{'field':'networkbulk'+str(n),'kind':'stated_fact',
        'value':'коллекция '+str(n)},'basis':{'inline':{'id':'networkbulk'+str(n),'rev':1,'speaker':'u7',
        'origin':'form','at':now,'modality':'text','text':'Коллекция номер '+str(n)}}},'networkbulk'+str(n)))
corrected_bulk=accepted('a','/sessions/'+sid+'/commands',{'op':'revise','area':'relation',
    'write_ref':opened['a']['write_ref'],'if_version':bulk[-1]['stamp']['version'],
    'record_id':bulk[0]['record_id'],'fact':{'field':'networkbulk0','kind':'stated_fact','value':'коллекция исправлена'},
    'basis':{'inline':{'id':'networkbulk-corrected','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Коллекция исправлена'}}},'networkbulk-corrected')
status,bulk_packet=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer','query':'коллекция',
    'view':{'mode':'changes','since_version':barrier},'budget':{'tokens':8192,'encoding':'o200k_base'}})
assert status==200 and 'коллекция исправлена' in bulk_packet['rendered'], (status,bulk_packet)
assert bulk[0]['record_id'] in [b.get('record_id') for b in bulk_packet['blocks'][:2]]
assert len(bulk_packet['blocks'])<=128
past_day=(datetime.now(timezone.utc)-timedelta(days=1)).date().isoformat()
past_plan=accepted('a','/sessions/'+sid+'/commands',{'op':'remember','area':'relation',
    'write_ref':opened['a']['write_ref'],'fact':{'field':'past-audition','kind':'reported_plan',
        'value':'прошедшее прослушивание','outcome':'planned',
        'when':{'precision':'day','date':past_day,'zone':'UTC'}},
    'basis':{'inline':{'id':'past-audition-source','rev':1,'speaker':'u7','origin':'form','at':now,
                       'modality':'text','text':'Прошедшее прослушивание было запланировано'}}},'past-audition')
status,unknown=request('a','/sessions/'+sid+'/context',{'purpose':'direct_answer','query':'прослушивание',
    'budget':{'tokens':2048,'encoding':'o200k_base'}})
assert status==200, (status,unknown)
blocks=[item for item in unknown['blocks'] if item.get('record_id')==past_plan['record_id']]
assert len(blocks)==1 and blocks[0]['time']['status']=='outcome_unknown' and blocks[0]['use']=='may_ask', blocks
assert 'outcome_unknown' in unknown['rendered'], unknown
print('Compose Memory network flow: correction, record forget, independent fact, application isolation: OK')
