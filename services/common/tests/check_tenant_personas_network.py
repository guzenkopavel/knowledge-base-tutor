"""AC-06 subset through Memory and User Profile HTTP, with two tenants in one app."""
from datetime import datetime, timezone
import hashlib
import sys

import psycopg
import requests
from services.common.register import register

APP = 'tenant-personas'
TENANTS = ('studio', 'second')
PERSONAS = ('mira', 'vera')


def token(tenant):
    return 'tenant-personas-' + tenant


def seed(service):
    with psycopg.connect('') as db:
        for tenant in TENANTS:
            permissions = (['session.open', 'event.write', 'memory.write_explicit', 'memory.search',
                            'memory.context', 'context.read'] if service == 'memory' else
                           ['profile.manage', 'profile.write', 'profile.project'])
            config = {'memory_mode': 'standard', 'profile_integration': True} if service == 'memory' else {}
            register(db, {'app_id': APP, 'config_revision': 1, 'config': config, 'tenants': list(TENANTS),
                'credential': {'sha256': hashlib.sha256(token(tenant).encode()).hexdigest(),
                    'principal': 'backend', 'tenants': [tenant], 'permissions': permissions}})
            for persona in PERSONAS:
                for channel in (('web', 'telegram') if persona == 'mira' else ('web',)):
                    relation = 'relation-' + persona
                    if service == 'memory':
                        from services.memory.register_contact import register_contact
                        register_contact(db, {'app_id': APP, 'tenant': tenant, 'principal': 'backend',
                            'user': 'u', 'persona': persona, 'relation': relation, 'channel': channel,
                            'audience': 'private', 'speakers': [{'role': 'user', 'id': 'u'}]})
                    else:
                        from services.common.register_subject import register_subject
                        from services.user_profile.register_projection import register_projection
                        register_subject(db, {'app_id': APP, 'tenant': tenant, 'principal': 'backend', 'user': 'u'})
                        register_projection(db, {'app_id': APP, 'tenant': tenant, 'principal': 'backend',
                            'user': 'u', 'persona': persona, 'relation': relation, 'channel': channel,
                            'audience': 'private', 'scene': None, 'branch': 'main', 'allow_initiative': False})


def exercise():
    bases = {'memory': 'http://127.0.0.1:8000/v1', 'profile': 'http://user-profile:8000/v1'}
    def call(service, tenant, path, body, key=None):
        headers = {'Authorization': 'Bearer ' + token(tenant)}
        if key:
            headers['Idempotency-Key'] = key
        result = requests.post(bases[service] + path, json=body, headers=headers, timeout=20)
        assert result.ok, (service, tenant, path, result.status_code, result.text)
        return result.json()
    sessions, refs, claims, packets = {}, {}, {}, {}
    for tenant in TENANTS:
        preference = 'compact' if tenant == 'studio' else 'detailed'
        claim = {'expected_profile_version': 0, 'input': {'fact': {'field': 'human.length',
            'kind': 'stated_preference', 'value': preference}, 'basis': {'type': 'setting', 'form_id': 'length'}}}
        claims[tenant] = call('profile', tenant, '/users/u/claims', claim, 'claim')
        for persona in PERSONAS:
            for channel in (('web', 'telegram') if persona == 'mira' else ('web',)):
                select = {'user': 'u', 'persona': persona, 'channel': channel, 'audience': 'private'}
                opened = call('memory', tenant, '/sessions', {'client_session': persona + '-' + channel,
                    'select': select}, 'open-' + persona + '-' + channel)
                sessions[tenant, persona, channel] = opened
                now = datetime.now(timezone.utc).isoformat()
                projection = call('profile', tenant, '/users/u/views', {'read_id': persona + '-' + channel,
                    'scope': {'tenant': tenant, 'user': 'u', 'persona': persona,
                              'relation': 'relation-' + persona, 'channel': channel, 'audience': 'private',
                              'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now, 'mode': 'live'})
                assert [(item['field'], item['value']) for item in projection['features']
                        if item['field'] == 'human.length'] == [('human.length', preference)], projection
        opened = sessions[tenant, 'mira', 'web']
        path = '/sessions/' + opened['session_id']
        marker = 'орбита ' + tenant
        event = {'meta': {'event_id': 'event', 'source_id': 'source', 'source_rev': 1, 'turn_id': 'turn',
            'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': marker}}
        source = call('memory', tenant, path + '/events', {'write_ref': opened['write_ref'],
            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
            'event': event}, 'event')['source']
        refs[tenant] = source
        call('memory', tenant, path + '/commands', {'op': 'remember', 'area': 'relation',
            'write_ref': opened['write_ref'], 'fact': {'field': 'orbit', 'kind': 'stated_fact', 'value': marker},
            'basis': {'refs': [source]}}, 'remember')
        vera = sessions[tenant, 'vera', 'web']
        call('memory', tenant, '/sessions/' + vera['session_id'] + '/commands', {
            'op': 'remember', 'area': 'relation', 'write_ref': vera['write_ref'],
            'fact': {'field': 'address', 'kind': 'stated_preference', 'value': 'вы'},
            'basis': {'inline': {'id': 'vera-address', 'rev': 1, 'speaker': 'u', 'origin': 'form',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text', 'text': 'Обращайся на вы'}}},
            'vera-address')

    for tenant in TENANTS:
        other = next(item for item in TENANTS if item != tenant)
        web, telegram = (sessions[tenant, 'mira', channel] for channel in ('web', 'telegram'))
        assert web['session_id'] != telegram['session_id']
        for persona, channel, ref, expected in (('mira', 'telegram', refs[tenant], True),
                ('vera', 'web', refs[tenant], False), ('mira', 'web', refs[other], False)):
            path = '/sessions/' + sessions[tenant, persona, channel]['session_id']
            result = call('memory', tenant, path + '/recall', {'lookup': {'by_refs': [ref]},
                'purpose': 'direct_answer'})
            assert bool(result['hits']) == expected, (tenant, persona, channel, result)
        for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
            path = '/sessions/' + sessions[tenant, persona, channel]['session_id']
            turn = 'context-' + persona + '-' + channel
            packet = call('memory', tenant, path + '/context', {'purpose': 'direct_answer', 'turn_id': turn,
                'query': 'орбита',
                'budget': {'tokens': 4096, 'encoding': 'o200k_base'}})
            typed = call('memory', tenant, path + '/turn-inputs', {'turn_id': turn, 'packet_id': packet['packet_id']})
            packets[tenant, persona, channel] = (turn, packet['packet_id'])
            values = [(item['area'], item['field'], item['value']) for item in typed['inputs']]
            preference = 'compact' if tenant == 'studio' else 'detailed'
            assert ('profile', 'human.length', preference) in values, values
            assert (('relation', 'address', 'вы') in values) == (persona == 'vera'), values
            assert ('орбита ' + tenant in packet['rendered']) == (persona == 'mira'), packet
            assert 'орбита ' + other not in packet['rendered'], packet
    corrected = {'action': 'replace', 'expected_profile_version': 1, 'expected_revision': 1,
        'input': {'fact': {'field': 'human.length', 'kind': 'stated_preference', 'value': 'detailed'},
                  'basis': {'type': 'setting', 'form_id': 'length-corrected'}}}
    call('profile', 'studio', '/users/u/claims/' + claims['studio']['claim_id'] + '/changes', corrected, 'correct')
    for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
        path = '/sessions/' + sessions['studio', persona, channel]['session_id']
        turn, packet_id = packets['studio', persona, channel]
        stale = requests.post(bases['memory'] + path + '/turn-inputs',
            headers={'Authorization': 'Bearer ' + token('studio')},
            json={'turn_id': turn, 'packet_id': packet_id}, timeout=20)
        assert stale.status_code == 409, (stale.status_code, stale.text)
        updated_turn = turn + '-updated'
        current = call('memory', 'studio', path + '/context', {'purpose': 'direct_answer',
            'turn_id': updated_turn, 'budget': {'tokens': 4096, 'encoding': 'o200k_base'}})
        typed = call('memory', 'studio', path + '/turn-inputs', {'turn_id': updated_turn,
            'packet_id': current['packet_id']})
        assert any(item['area'] == 'profile' and item['field'] == 'human.length' and item['value'] == 'detailed'
                   for item in typed['inputs']), typed
        assert any(item['area'] == 'relation' and item['field'] == 'address' and item['value'] == 'вы'
                   for item in typed['inputs']) == (persona == 'vera'), typed
    other_turn, other_packet = packets['second', 'mira', 'web']
    other_path = '/sessions/' + sessions['second', 'mira', 'web']['session_id']
    other_inputs = call('memory', 'second', other_path + '/turn-inputs', {'turn_id': other_turn,
        'packet_id': other_packet})
    assert any(item['area'] == 'profile' and item['field'] == 'human.length' and item['value'] == 'detailed'
               for item in other_inputs['inputs']), other_inputs
    print('Partial AC-06: two tenants, combined profile and separate relation context: OK')


if __name__ == '__main__':
    if sys.argv[1] in ('memory', 'profile'):
        seed(sys.argv[1])
    else:
        exercise()
