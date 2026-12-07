"""Explicit local facts, their revisions and authorized source references."""
import json

from services.memory.events import EventConflict, MemoryDisabled, StaleContext, _digest
from services.memory.policies import VersionConflict, lock_authorized_session
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


class RecordNotFound(Exception):
    pass


class BasisNotAllowed(Exception):
    pass


class AmbiguousCondition(Exception):
    pass


def _event_target(connection, identity, session, scope, scene, branch, area, source, exclude):
    # A source can discuss multiple events. Never infer which one the caller
    # meant: exactly one explicit logical event must use this initial revision.
    rows = connection.execute('''SELECT DISTINCT m.record_id,r.rev FROM memory_records m
      JOIN memory_record_basis b ON b.record_id=m.record_id
      JOIN memory_record_revisions r ON (r.record_id,r.rev)=(b.record_id,b.record_rev)
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.revoked_at IS NULL AND (m.area='relation' OR
          (%s='scene' AND m.area='scene' AND m.scene_key=%s AND m.branch=%s))
        AND b.source_id=%s AND b.source_rev=%s AND r.source_status='explicit'
        AND r.fact->>'kind' IN ('reported_plan','reported_event') AND m.record_id<>%s
      ORDER BY m.record_id,r.rev''', scope+(area,scene,branch,source['id'],source['rev'],exclude)).fetchall()
    authorized = set()
    for record_id,revision in rows:
        basis = connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
          WHERE record_id=%s AND record_rev=%s''',(record_id,revision)).fetchall()
        try:
            for source_id,source_rev in basis:
                _source_by_ref(connection,identity,session,{'id':source_id,'rev':source_rev},area)
        except BasisNotAllowed:
            continue
        authorized.add(record_id)
        if len(authorized) > 1:
            break
    if len(authorized) != 1:
        raise AmbiguousCondition()
    return authorized.pop()


def _validate_area(area, scene):
    if area == 'scene' and not scene:
        raise BasisNotAllowed()


def _authorize_reminder(connection, identity, session, scope, area, fact, refs, *, action='create'):
    """Check owner and operator authorization while record locks are held."""
    from services.memory.occurrence_time import AmbiguousReminderTime, reminder_time
    from services.memory.policy_definitions import resolve_policy
    if (area != 'relation' or session[5] or not refs or not isinstance(fact.get('value'),str)
            or not 1 <= len(fact['value']) <= 1024):
        raise BasisNotAllowed()
    try:
        reminder_time(fact)
    except AmbiguousReminderTime:
        raise BasisNotAllowed() from None
    if fact.get('outcome') not in ('planned','moved','cancelled'):
        raise BasisNotAllowed()
    row = connection.execute('''SELECT policy_ref FROM memory_pair_policies
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
    try:
        policy=resolve_policy(identity.config,row[0]) if row else None
    except ValueError:
        raise BasisNotAllowed() from None
    settings=policy['reminders'] if policy else None
    if action not in ('create','dispatch') or not settings or not settings[action] or session[7] not in settings['channels']:
        raise BasisNotAllowed()
    for ref in refs:
        speaker,explicit = _source_by_ref(connection,identity,session,ref,area)
        event = connection.execute('''SELECT r.event FROM memory_event_sources s JOIN memory_event_revisions r
          ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
          =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
          WHERE s.service_id=%s AND s.current_rev=%s FOR SHARE OF s''',(ref['id'],ref['rev'])).fetchone()
        if not event or not explicit or speaker != scope[2]:
            raise BasisNotAllowed()
        value=event[0]
        if 'inline' in value:
            if value['inline'].get('origin') not in ('conversation','form'):
                raise BasisNotAllowed()
        elif (value.get('meta',{}).get('origin') not in ('conversation','form')
              or value.get('data',{}).get('kind') != 'message'
              or value['data'].get('stage') != 'final_input'):
            raise BasisNotAllowed()


def _source_redacted(connection, source_id, area, scene, branch):
    return bool(connection.execute('''SELECT 1 FROM memory_source_redactions
      WHERE source_id=%s AND (area='relation' OR (area='scene' AND scene_key=%s AND branch=%s)) LIMIT 1''',
      (source_id, scene, branch)).fetchone())


def _source_by_ref(connection, identity, session, ref, area):
    tenant, user, persona, _, _, scene, branch = session[:7]
    row = connection.execute('''SELECT s.scene_key,s.branch,s.current_rev,s.revoked_at,r.event,s.source_kind
      FROM memory_event_sources s JOIN memory_event_revisions r
       ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
        = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
      JOIN memory_sessions original ON original.session_id=s.session_id
      JOIN memory_scope_grants g ON
       (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch)
        = (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
           original.audience,original.scene_key,original.branch)
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s) AND s.service_id=%s
       AND r.source_rev=%s AND g.principal=%s FOR SHARE OF s,g''',
      (identity.app_id, tenant, user, persona, ref['id'], ref['rev'], identity.principal)).fetchone()
    if (not row or row[3] is not None or row[2] != ref['rev'] or
            _source_redacted(connection, ref['id'], area, scene, branch) or
            (row[0] and (area != 'scene' or (row[0], row[1]) != (scene, branch)))):
        raise BasisNotAllowed()
    if row[5] == 'inline':
        source = row[4]['inline']
        return source['speaker'], source['speaker'] == user and source['origin'] != 'inference'
    source = row[4]['meta']
    return source['speaker'], source['role'] == 'user' and source['origin'] != 'inference'


def _inline_source(connection, identity, session_id, session, inline, area):
    tenant, user, persona, _, _, scene, branch, channel, audience = session
    if scene and area != 'scene':
        raise BasisNotAllowed()
    authority = connection.execute('''SELECT role FROM memory_speaker_grants
      WHERE (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,speaker)
         = (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''',
      (identity.app_id, tenant, identity.principal, user, persona, channel, audience, scene, branch,
       inline['speaker'])).fetchall()
    if not authority:
        raise ContactNotAuthorized()
    scope = (identity.app_id, tenant, user, persona)
    if connection.execute('''SELECT 1 FROM memory_policy_intervals
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
       AND %s::timestamptz>=paused_from AND (paused_until IS NULL OR %s::timestamptz<paused_until)
      LIMIT 1''', scope + (inline['at'], inline['at'])).fetchone():
        raise StaleContext()
    source_key = scope + (identity.principal, scene, branch, inline['id'])
    source = connection.execute('''SELECT service_id,current_rev,revoked_at,source_kind
      FROM memory_event_sources WHERE
      (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)=(%s,%s,%s,%s,%s,%s,%s,%s)
      FOR UPDATE''', source_key).fetchone()
    if source and source[2] is not None:
        raise StaleContext()
    if source and _source_redacted(connection, source[0], area, scene, branch):
        raise StaleContext()
    if source and source[3] != 'inline':
        raise EventConflict()
    content = {'inline': inline}
    digest = _digest(content)
    revision = connection.execute('''SELECT event_hash FROM memory_event_revisions
      WHERE (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev)
          = (%s,%s,%s,%s,%s,%s,%s,%s,%s)''', source_key + (inline['rev'],)).fetchone()
    if revision:
        if not source or bytes(revision[0]) != digest or source[1] != inline['rev']:
            raise EventConflict()
        return {'authority': 'service', 'id': source[0], 'rev': inline['rev']}, None
    if source:
        if inline['rev'] != source[1] + 1:
            raise EventConflict()
        service_id = source[0]
        connection.execute('''UPDATE memory_event_sources SET current_rev=%s WHERE
          (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)=(%s,%s,%s,%s,%s,%s,%s,%s)''',
          (inline['rev'],) + source_key)
    else:
        if inline['rev'] != 1:
            raise EventConflict()
        service_id = new_id('src')
        connection.execute('''INSERT INTO memory_event_sources
          (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,
           service_id,session_id,seq,turn_id,current_rev,source_kind)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,NULL,%s,'inline')''',
          source_key + (service_id, session_id, inline['rev']))
    connection.execute('''INSERT INTO memory_event_revisions
      (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev,event_id,event,event_hash)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)''',
      source_key + (inline['rev'], new_id('inline'), json.dumps(content, ensure_ascii=False), digest))
    return {'authority': 'service', 'id': service_id, 'rev': inline['rev']}, ('source.revised' if source else 'source.created')


def write_record(connection, identity, session_id, body, key, *, profile_baseline=None):
    """Commit the source, explicit record revision, intention and outbox atomically."""
    operation, area = body['op'], body['area']
    digest = _digest(body)
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        _validate_area(area, scene)
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT write_enabled,policy_epoch,write_ref FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        if body['write_ref'] != policy[2]:
            raise StaleContext()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, operation, session_id, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            receipt = prior[1]
            valid = connection.execute('''SELECT 1 FROM memory_records m WHERE m.record_id=%s AND m.revoked_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM memory_record_basis b JOIN memory_event_sources s ON s.service_id=b.source_id
                WHERE b.record_id=m.record_id AND b.record_rev=%s AND (s.revoked_at IS NOT NULL OR s.current_rev<>b.source_rev))
              AND NOT EXISTS (SELECT 1 FROM memory_record_conditions c JOIN memory_event_sources s ON s.service_id=c.source_id
                WHERE c.record_id=m.record_id AND c.record_rev=%s AND (s.revoked_at IS NOT NULL OR s.current_rev<>c.source_rev))''',
              (receipt['record_id'], receipt['record_rev'], receipt['record_rev'])).fetchone()
            if not valid:
                raise StaleContext()
            source_refs = connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
              WHERE record_id=%s AND record_rev=%s UNION
              SELECT source_id,source_rev FROM memory_record_conditions WHERE record_id=%s AND record_rev=%s''',
              (receipt['record_id'], receipt['record_rev'], receipt['record_id'], receipt['record_rev'])).fetchall()
            for source_id, source_rev in source_refs:
                _source_by_ref(connection, identity, session, {'id': source_id, 'rev': source_rev}, area)
            return receipt
        if operation == 'revise' and body['if_version'] != version:
            raise VersionConflict(version)
        if operation == 'revise':
            record = connection.execute('''SELECT current_rev,revoked_at FROM memory_records WHERE
              (app_id,tenant_id,user_id,persona_id,record_id,area)=(%s,%s,%s,%s,%s,%s)
              AND (area='relation' OR (scene_key=%s AND branch=%s)) FOR UPDATE''',
              scope + (body['record_id'], area, scene, branch)).fetchone()
            if not record or record[1] is not None:
                raise RecordNotFound()
            record_id, record_rev = body['record_id'], record[0] + 1
        else:
            record_id, record_rev = new_id('m'), 1
        inline_ref = None
        source_change = None
        if 'inline' in body['basis']:
            inline = body['basis']['inline']
            inline_ref, source_change = _inline_source(connection, identity, session_id, session, inline, area)
            if (source_change and profile_baseline is not None
                    and profile_baseline[:4] == (identity.app_id, tenant, user, identity.config_revision)
                    and type(profile_baseline[4]) is int and profile_baseline[4] >= 0
                    and inline['speaker'] == user and inline['origin'] in ('conversation','form')):
                connection.execute('''INSERT INTO memory_source_profile_baselines
                  (source_id,source_rev,app_id,tenant_id,user_id,config_revision,owner_version)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)''',
                  (inline_ref['id'],inline_ref['rev'],*profile_baseline))
            refs = [inline_ref]
            provenance = [(inline['speaker'], inline['speaker'] == user and inline['origin'] != 'inference')]
        else:
            refs = body['basis']['refs']
            provenance = [_source_by_ref(connection, identity, session, ref, area) for ref in refs]
            if len({(ref['id'], ref['rev']) for ref in refs}) != len(refs):
                raise BasisNotAllowed()
        fact = body['fact']
        if fact['kind'] == 'reminder_request':
            _authorize_reminder(connection,identity,session,scope,area,fact,refs)
        conditions = []
        if 'until_event' in fact:
            conditions.append(('until',fact['until_event']))
        if fact.get('when', {}).get('precision') == 'after_event' and 'trigger' in fact['when']:
            conditions.append(('after',fact['when']['trigger']))
        targets = []
        for kind,condition in conditions:
            _source_by_ref(connection, identity, session, condition, area)
            targets.append((kind,_event_target(connection,identity,session,scope,scene,branch,area,condition,record_id)))
        version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        if operation == 'remember':
            connection.execute('''INSERT INTO memory_records
              (record_id,app_id,tenant_id,user_id,persona_id,scene_key,branch,area,current_rev)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (record_id,) + scope + (scene if area == 'scene' else '', branch, area, record_rev))
        else:
            connection.execute('UPDATE memory_records SET current_rev=%s WHERE record_id=%s', (record_rev, record_id))
        revised_at = connection.execute('''INSERT INTO memory_record_revisions
          (record_id,rev,version,fact,actor,source_status) VALUES (%s,%s,%s,%s::jsonb,%s,%s)
          RETURNING revised_at''', (record_id, record_rev, version, json.dumps(body['fact'], ensure_ascii=False),
                                    provenance[0][0], 'explicit' if all(p[1] for p in provenance) else 'derived')).fetchone()[0]
        for ref in refs:
            connection.execute('''INSERT INTO memory_record_basis (record_id,record_rev,source_id,source_rev)
              VALUES (%s,%s,%s,%s)''', (record_id, record_rev, ref['id'], ref['rev']))
        for _,ref in conditions:
            connection.execute('''INSERT INTO memory_record_conditions (record_id,record_rev,source_id,source_rev)
              VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (record_id, record_rev, ref['id'], ref['rev']))
        for kind,target in targets:
            connection.execute('''INSERT INTO memory_event_condition_targets
              (record_id,record_rev,condition_kind,target_record_id) VALUES (%s,%s,%s,%s)''',
              (record_id,record_rev,kind,target))
        if source_change:
            connection.execute('''INSERT INTO memory_outbox (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', (new_id('out'),) + scope +
              (version, source_change, json.dumps({'source_id': inline_ref['id'], 'rev': inline_ref['rev']})))
        connection.execute('''INSERT INTO memory_outbox (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', (new_id('out'),) + scope +
          (version, 'record.revised' if operation == 'revise' else 'record.created',
           json.dumps({'record_id': record_id, 'rev': record_rev})))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': policy[1],
                   'branch_rev': branch_rev}, 'applied': 'accepted', 'area': area,
                   'record_id': record_id, 'record_rev': record_rev, 'revised_at': revised_at.isoformat()}
        if inline_ref:
            receipt['source'] = inline_ref
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (digest, session_id, json.dumps(receipt)))
        return receipt
