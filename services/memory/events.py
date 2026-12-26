"""Atomic event ingestion with provenance, revision and policy barriers."""
from hashlib import sha256
import json

import psycopg

from services.memory.policies import lock_authorized_session
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


class MemoryDisabled(Exception):
    pass


class StaleContext(Exception):
    pass


class InvalidEvent(Exception):
    pass


class EventConflict(Exception):
    pass


class OpenTurn(Exception):
    pass


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()


def _turn_action(connection, session_id, event):
    meta, data = event['meta'], event['data']
    turn_id, kind = meta['turn_id'], data['kind']
    allowed_roles = {
        'delivery': {'agent', 'tool', 'importer'},
        'tool_call': {'persona', 'agent', 'importer'},
        'tool_result': {'tool', 'agent', 'importer'},
        'handoff': {'persona', 'agent', 'importer'},
        'turn_end': {'persona', 'agent', 'importer'},
    }
    if kind == 'message':
        allowed = {'user', 'importer'} if data['stage'] == 'final_input' else {'persona', 'agent', 'importer'}
    else:
        allowed = allowed_roles[kind]
    if meta['role'] not in allowed:
        raise InvalidEvent()
    connection.execute('''INSERT INTO memory_turns(session_id,turn_id) VALUES (%s,%s)
      ON CONFLICT DO NOTHING''', (session_id, turn_id))
    closed = connection.execute('SELECT closed FROM memory_turns WHERE session_id=%s AND turn_id=%s FOR UPDATE',
                                (session_id, turn_id)).fetchone()[0]
    if closed and kind != 'delivery':
        raise InvalidEvent()
    if kind == 'tool_call':
        inserted = connection.execute('''INSERT INTO memory_tool_calls(session_id,turn_id,call_id)
          VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING call_id''',
          (session_id, turn_id, data['call_id'])).fetchone()
        if not inserted:
            raise InvalidEvent()
    elif kind in ('tool_result', 'handoff'):
        call = connection.execute('''SELECT completed FROM memory_tool_calls
          WHERE session_id=%s AND turn_id=%s AND call_id=%s FOR UPDATE''',
          (session_id, turn_id, data['call_id'])).fetchone()
        if not call or call[0]:
            raise InvalidEvent()
        if kind == 'tool_result':
            connection.execute('UPDATE memory_tool_calls SET completed=true WHERE session_id=%s AND call_id=%s',
                               (session_id, data['call_id']))
    elif kind == 'turn_end':
        if connection.execute('''SELECT 1 FROM memory_tool_calls
          WHERE session_id=%s AND turn_id=%s AND NOT completed LIMIT 1''', (session_id, turn_id)).fetchone():
            raise OpenTurn()
        connection.execute('UPDATE memory_turns SET closed=true WHERE session_id=%s AND turn_id=%s',
                           (session_id, turn_id))
    elif kind == 'delivery':
        target = data['target']
        row = connection.execute('''SELECT s.current_rev,s.revoked_at,r.event
          FROM memory_event_sources s JOIN memory_event_revisions r
            ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
             = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
          WHERE s.session_id=%s AND s.service_id=%s AND r.source_rev=%s FOR SHARE OF s''',
          (session_id, target['id'], target['rev'])).fetchone()
        if (not row or row[1] is not None or row[0] != target['rev']
                or row[2]['data'].get('kind') != 'message' or row[2]['data'].get('stage') != 'generated'
                or row[2]['meta']['turn_id'] != turn_id
                or data['prefix_chars'] > len(row[2]['data']['text'])):
            raise InvalidEvent()
        previous = connection.execute('''SELECT max((r.event->'data'->>'prefix_chars')::integer)
          FROM memory_event_sources s JOIN memory_event_revisions r
            ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
             = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
          WHERE s.session_id=%s AND s.revoked_at IS NULL AND r.event->'data'->>'kind'='delivery'
            AND r.event->'data'->'target'->>'id'=%s AND (r.event->'data'->'target'->>'rev')::integer=%s
            AND r.event->'data'->>'confirmed'=%s''',
          (session_id, target['id'], target['rev'], data['confirmed'])).fetchone()[0]
        if previous is not None and data['prefix_chars'] < previous:
            raise InvalidEvent()


def append_event(connection, identity, session_id, body, key, *, profile_baseline=None, with_change=False):
    """Write an envelope and its outbox record together or make no change."""
    def result(receipt, changed):
        return (receipt, changed) if with_change else receipt
    event = body['event']
    meta, data = event['meta'], event['data']
    body_hash, event_hash = _digest(body), _digest(event)
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, last_seq, scene, branch, channel, audience = session
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT write_enabled,policy_epoch,write_ref FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        if (body['policy_epoch'], body['write_ref'], body['branch_rev']) != (policy[1], policy[2], branch_rev):
            raise StaleContext()
        grant = connection.execute('''SELECT 1 FROM memory_speaker_grants
          WHERE (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker)
             = (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''',
          (identity.app_id, tenant, identity.principal, user, persona, channel, audience, scene, branch,
           meta['role'], meta['speaker'])).fetchone()
        if not grant:
            raise ContactNotAuthorized()
        if connection.execute('''SELECT 1 FROM memory_policy_intervals
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
            AND %s::timestamptz >= paused_from AND (paused_until IS NULL OR %s::timestamptz < paused_until)
          LIMIT 1''', scope + (meta['at'], meta['at'])).fetchone():
            raise StaleContext()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'appendEvent', session_id, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        source_key = scope + (identity.principal, scene, branch, meta['source_id'])
        source = connection.execute('''SELECT service_id,session_id,seq,turn_id,current_rev,revoked_at,source_kind
          FROM memory_event_sources WHERE
          (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)=(%s,%s,%s,%s,%s,%s,%s,%s)
          FOR UPDATE''', source_key).fetchone()
        if source and source[5] is not None:
            raise StaleContext()
        if source and source[6] != 'event':
            raise EventConflict()
        if prior:
            if bytes(prior[0]) != body_hash:
                raise IdempotencyConflict()
            return result(prior[1], False)
        if body.get('attests') and body['attests']['through_seq'] > last_seq:
            raise InvalidEvent()
        existing_revision = connection.execute('''SELECT event_hash FROM memory_event_revisions
          WHERE (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev)
              = (%s,%s,%s,%s,%s,%s,%s,%s,%s)''', source_key + (meta['source_rev'],)).fetchone()
        if existing_revision:
            if not source or source[1] != session_id or bytes(existing_revision[0]) != event_hash:
                raise EventConflict()
            applied, seq, service_id = 'already_present', source[2], source[0]
        else:
            if source:
                if (source[1] != session_id or source[3] != meta['turn_id']
                        or meta['source_rev'] != source[4] + 1 or data['kind'] != 'message'):
                    raise EventConflict()
                old = connection.execute('''SELECT event FROM memory_event_revisions
                  WHERE (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev)
                    = (%s,%s,%s,%s,%s,%s,%s,%s,%s)''', source_key + (source[4],)).fetchone()[0]
                if (old['data']['kind'] != 'message' or old['data']['stage'] != data['stage']
                        or any(old['meta'][name] != meta[name] for name in ('role', 'speaker', 'origin', 'modality'))):
                    raise EventConflict()
                seq, service_id = source[2], source[0]
                connection.execute('''UPDATE memory_event_sources SET current_rev=%s WHERE
                  (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)=(%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (meta['source_rev'],) + source_key)
            else:
                if meta['source_rev'] != 1:
                    raise EventConflict()
                _turn_action(connection, session_id, event)
                seq, service_id = last_seq + 1, new_id('src')
                connection.execute('''UPDATE memory_sessions SET last_seq=%s WHERE session_id=%s''', (seq, session_id))
                try:
                    connection.execute('''INSERT INTO memory_event_sources
                      (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,
                       service_id,session_id,seq,turn_id,current_rev)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                      source_key + (service_id, session_id, seq, meta['turn_id'], meta['source_rev']))
                except psycopg.Error as error:
                    # Migration 0100 checks unseen IDs inside INSERT, without an extra round trip.
                    if error.sqlstate == 'PVR01':
                        raise StaleContext() from None
                    raise
            connection.execute('''INSERT INTO memory_event_revisions
              (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev,event_id,event,event_hash)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)''',
              source_key + (meta['source_rev'], meta['event_id'], json.dumps(event, ensure_ascii=False), event_hash))
            if (profile_baseline is not None
                    and profile_baseline[:4] == (identity.app_id, tenant, user, identity.config_revision)
                    and type(profile_baseline[4]) is int and profile_baseline[4] >= 0
                    and meta['role'] == 'user' and meta['speaker'] == user
                    and data['kind'] == 'message' and data['stage'] == 'final_input'):
                connection.execute('''INSERT INTO memory_source_profile_baselines
                  (source_id,source_rev,app_id,tenant_id,user_id,config_revision,owner_version)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)''',
                  (service_id,meta['source_rev'],*profile_baseline))
            if data['kind'] == 'delivery':
                target = data['target']
                connection.execute('''INSERT INTO memory_source_dependencies(derived_id,basis_id,basis_rev)
                  VALUES (%s,%s,%s)''', (service_id, target['id'], target['rev']))
            elif data['kind'] in ('tool_result', 'handoff'):
                call = connection.execute('''SELECT s.service_id,s.current_rev FROM memory_event_sources s
                  JOIN memory_event_revisions r ON
                    (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                     = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                  WHERE s.session_id=%s AND s.revoked_at IS NULL AND r.event->'data'->>'kind'='tool_call'
                    AND r.event->'data'->>'call_id'=%s AND r.event->'meta'->>'turn_id'=%s FOR SHARE OF s''',
                  (session_id, data['call_id'], meta['turn_id'])).fetchone()
                if not call:
                    raise InvalidEvent()
                connection.execute('''INSERT INTO memory_source_dependencies(derived_id,basis_id,basis_rev)
                  VALUES (%s,%s,%s)''', (service_id, call[0], call[1]))
            version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
            connection.execute('''INSERT INTO memory_source_versions (source_id,source_rev,version)
              VALUES (%s,%s,%s)''', (service_id, meta['source_rev'], version))
            connection.execute('''INSERT INTO memory_outbox (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', (new_id('out'),) + scope +
              (version, 'source.revised' if source else 'source.created', json.dumps({'source_id': service_id, 'rev': meta['source_rev']})))
            from services.memory.story_inputs import enqueue as enqueue_story_input
            enqueue_story_input(connection, identity, scope, session, service_id, meta['source_rev'],
                                version, meta, data)
            applied = 'accepted'
        if body.get('attests'):
            att = body['attests']
            connection.execute('''INSERT INTO memory_attestations
              (session_id,principal,stream,from_seq,through_seq,event_source_id) VALUES (%s,%s,%s,%s,%s,%s)
              ON CONFLICT DO NOTHING''', (session_id, identity.principal, att['stream'], att['from_seq'], att['through_seq'], service_id))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': policy[1],
                   'branch_rev': branch_rev}, 'applied': applied, 'seq': seq,
                   'source': {'authority': 'service', 'id': service_id, 'rev': meta['source_rev']},
                   'area': 'scene' if scene else 'relation'}
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (body_hash, session_id, json.dumps(receipt)))
        return result(receipt, applied == 'accepted')
