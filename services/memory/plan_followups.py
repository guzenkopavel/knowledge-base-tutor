"""One follow-up per authorized plan, with distinct reservation and delivery."""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfoNotFoundError

from services.memory.events import MemoryDisabled
from services.memory.policies import lock_authorized_session
from services.memory.recall import recall_sources
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import new_id
from services.memory.temporal import _interval, time_reading


_TOPIC_INVITATION = re.compile(r'давай(?:те)? (?:снова )?поговорим о собеседовании[.!?]?', re.IGNORECASE)
_QUESTION = 'Есть новости о собеседовании?'
_REPLIES = (
    (re.compile(r'(?:да[,!.]? )?(?:вс[её] |собеседование |интервью )?прошло (?:очень )?хорошо'), 'good'),
    (re.compile(r'(?:да[,!.]? )?(?:вс[её] |собеседование |интервью )?прошло плохо'), 'bad'),
    (re.compile(r'(?:(?:его|собеседование) )?(?:отменили|отменилось)'), 'cancelled'),
    (re.compile(r'(?:да[,!.]? )?(?:сходил[аи]?|прошло)[,.]? жду (?:решения|ответа)'), 'waiting'),
)


def _reply_outcome(text):
    normalized = ' '.join(text.lower().split()).rstrip('.!')
    return next((outcome for phrase, outcome in _REPLIES if phrase.fullmatch(normalized)), None)


def _source_hits(connection, identity, session_id, refs, purpose='direct_answer'):
    return recall_sources(connection, identity, session_id, {
        'lookup': {'by_refs': [{'id': source, 'rev': rev} for source, rev in refs]},
        'purpose': purpose, 'view': {'mode': 'live'},
        'filters': {'area': 'relation', 'same_contact': True}, 'limit': len(refs)})['hits']


def _newer_topic_statement(connection, identity, session_id, after):
    for topic in ('собеседование', 'интервью'):
        recent = recall_sources(connection, identity, session_id, {
            'lookup': {'query': topic}, 'purpose': 'direct_answer', 'view': {'mode': 'live'},
            'filters': {'area': 'relation', 'same_contact': True, 'event_from': after+timedelta(microseconds=1)},
            'limit': 8})['hits']
        if len(recent) == 8 or any(not _TOPIC_INVITATION.fullmatch(hit['text'].strip()) for hit in recent):
            return True
    return False


def _reply_has_delivered_question(connection, session_id, turn_id, ref):
    # Both attachment and later reading depend on the persisted full delivery.
    params = {'session': session_id, 'turn': turn_id, 'reply': ref['id'], 'revision': ref['rev'],
              'question': _QUESTION}
    return connection.execute('''WITH events AS NOT MATERIALIZED (
      SELECT s.service_id,s.seq,s.turn_id,s.current_rev,s.revoked_at,r.event->'meta' AS meta,
             r.event->'data' AS body
      FROM memory_event_sources s JOIN memory_event_revisions r ON
        (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
        =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
      WHERE s.session_id=%(session)s AND s.source_kind='event'
    ), first_reply AS (
      SELECT e.* FROM events e
      WHERE e.turn_id<>%(turn)s AND e.meta->>'role'='user'
        AND e.body->>'kind'='message' AND e.body->>'stage'='final_input'
        AND e.seq>(SELECT max(q.seq) FROM events q WHERE q.turn_id=%(turn)s
                   AND q.meta->>'role'='user' AND q.body->>'stage'='final_input')
      ORDER BY e.seq LIMIT 1
    )
    SELECT 1 FROM first_reply u JOIN events q ON q.turn_id=%(turn)s
    JOIN events d ON d.turn_id=q.turn_id AND d.body->'target'->>'id'=q.service_id
      AND (d.body->'target'->>'rev')::integer=q.current_rev
    WHERE u.service_id=%(reply)s AND u.current_rev=%(revision)s AND u.revoked_at IS NULL
      AND q.revoked_at IS NULL AND d.revoked_at IS NULL AND d.seq<u.seq
      AND q.meta->>'role'='agent' AND q.body->>'stage'='generated' AND q.body->>'text'=%(question)s
      AND d.meta->>'role'='agent' AND d.meta->>'modality'=q.meta->>'modality'
      AND d.body->>'kind'='delivery' AND (d.body->>'prefix_chars')::integer=char_length(%(question)s)
      AND d.body->>'confirmed'=CASE d.meta->>'modality' WHEN 'voice' THEN 'played' WHEN 'text' THEN 'shown' END
      AND (u.meta->>'at')::timestamptz BETWEEN (d.meta->>'at')::timestamptz
                                          AND (d.meta->>'at')::timestamptz+interval '3 minutes'
      AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x
                      WHERE x.source_id IN (q.service_id,d.service_id) AND x.area='relation')
    LIMIT 1''', params).fetchone() is not None


def _reply_to_question(connection, identity, session_id, key, reservation, ref):
    if not _reply_has_delivered_question(connection, session_id, key[2], ref):
        return {'status': 'none'}
    basis = connection.execute('''SELECT b.source_id,b.source_rev
      FROM memory_records m JOIN memory_record_basis b ON (b.record_id,b.record_rev)=(m.record_id,m.current_rev)
      WHERE m.record_id=%s AND m.current_rev=%s AND m.revoked_at IS NULL''', reservation[:2]).fetchone()
    if not basis:
        return {'status': 'none'}
    hits = _source_hits(connection, identity, session_id, [basis, (ref['id'], ref['rev'])])
    reply = next((hit['text'] for hit in hits if hit['evidence']['ref'] == ref), None)
    if len(hits) != 2 or not reply or not _reply_outcome(reply):
        return {'status': 'none'}
    saved = connection.execute('''INSERT INTO memory_plan_followup_replies(attempt_id,source_id,source_rev)
      VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING attempt_id''', (key[0], ref['id'], ref['rev'])).fetchone()
    if not saved:
        saved = connection.execute('''SELECT 1 FROM memory_plan_followup_replies
          WHERE (attempt_id,source_id,source_rev)=(%s,%s,%s)''', (key[0], ref['id'], ref['rev'])).fetchone()
    return {'status': 'recorded' if saved else 'none'}


def _read_outcome(connection, identity, session_id, scope, now, body):
    plans = connection.execute('''SELECT r.fact,b.source_id,b.source_rev,p.source_id,p.source_rev,f.session_id,f.turn_id
      FROM memory_records m
      JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
      JOIN memory_record_basis b ON (b.record_id,b.record_rev)=(m.record_id,m.current_rev)
      JOIN memory_event_sources s ON s.service_id=b.source_id AND s.current_rev=b.source_rev
      JOIN memory_sessions original ON original.session_id=s.session_id
      JOIN memory_sessions active ON active.session_id=%s AND
        (active.channel,active.audience,active.scene_key,active.branch)
        =(original.channel,original.audience,original.scene_key,original.branch)
      LEFT JOIN memory_plan_followups f ON (f.record_id,f.record_rev)=(m.record_id,m.current_rev)
      LEFT JOIN memory_plan_followup_replies p ON p.attempt_id=f.attempt_id
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.area='relation' AND m.revoked_at IS NULL AND s.revoked_at IS NULL AND r.source_status='explicit'
        AND r.fact->>'kind'='reported_plan' AND r.fact->>'field'='plan.interview'
      ORDER BY r.version DESC,m.record_id LIMIT 17''', (session_id, *scope)).fetchall()
    if len(plans) == 17:
        # A truncated candidate set cannot prove either a match or ambiguity.
        return {'status': 'partial'}
    result = None
    for fact, source, rev, reply, reply_rev, question_session, question_turn in plans:
        try:
            when = time_reading(fact, now).get('when')
            interval = _interval(when) if when else None
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            continue
        if not interval or interval[0]>now:
            continue
        start, before = body.get('event_from'), body.get('event_before')
        if (start and (interval[1] or interval[0]) <= start) or (before and interval[0] >= before):
            continue
        refs = [(source, rev), (reply, reply_rev)] if reply else [(source, rev)]
        hits = _source_hits(connection, identity, session_id, refs)
        if not any(hit['evidence']['ref']['id'] == source for hit in hits):
            continue
        if result is not None:
            return {'status': 'ambiguous'}
        result = next((hit for hit in hits if hit['evidence']['ref']['id'] == reply), {})
        if result and not _reply_has_delivered_question(connection, question_session, question_turn,
                                                         result['evidence']['ref']):
            result = {}
    if result:
        outcome = _reply_outcome(result['text'])
        heard_at = datetime.fromisoformat(result['evidence']['at'])
        if outcome:
            if _newer_topic_statement(connection, identity, session_id, heard_at):
                return {'status': 'partial'}
            return {'status': 'outcome', 'outcome': outcome}
    return {'status': 'unknown' if result is not None else 'none'}


def _candidate(connection, identity, session_id, scope, now):
    rows = connection.execute('''SELECT m.record_id,m.current_rev,r.fact,b.source_id,b.source_rev,m.initiative
      FROM memory_records m
      JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
      JOIN memory_record_basis b ON (b.record_id,b.record_rev)=(m.record_id,m.current_rev)
      JOIN memory_event_sources s ON s.service_id=b.source_id AND s.current_rev=b.source_rev
      JOIN memory_sessions original ON original.session_id=s.session_id
      JOIN memory_sessions active ON active.session_id=%s AND
        (active.channel,active.audience,active.scene_key,active.branch)
        =(original.channel,original.audience,original.scene_key,original.branch)
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.area='relation' AND m.revoked_at IS NULL AND s.revoked_at IS NULL
        AND r.source_status='explicit' AND r.fact->>'kind'='reported_plan' AND r.fact->>'field'='plan.interview'
        AND NOT EXISTS (SELECT 1 FROM memory_record_basis other WHERE other.record_id=b.record_id
          AND other.record_rev=b.record_rev AND (other.source_id,other.source_rev)<>(b.source_id,b.source_rev))
      ORDER BY r.version DESC,m.record_id LIMIT 17''', (session_id, *scope)).fetchall()
    if len(rows) == 17:
        return None
    candidate = None
    for record, revision, fact, source, source_rev, initiative in rows:
        try:
            reading = time_reading(fact, now)
            when = reading.get('when')
            if reading['status'] != 'outcome_unknown' or not when:
                continue
            interval = _interval(when)
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            continue
        if not interval or not now-timedelta(days=21) <= (interval[1] or interval[0]) <= now:
            continue
        hits = _source_hits(connection, identity, session_id, [(source, source_rev)])
        if not hits:
            continue
        if candidate:
            return None
        candidate = record, revision, source, source_rev, initiative, datetime.fromisoformat(hits[0]['evidence']['at'])
    if not candidate:
        return None
    record, revision, source, source_rev, initiative, heard_at = candidate
    if initiative != 'allow' or not _source_hits(connection, identity, session_id, [(source, source_rev)], 'initiative'):
        return None
    if connection.execute('''SELECT 1 FROM memory_story_questions WHERE story_id=%s
          AND (state<>'held' OR expires_at>%s) LIMIT 1''', (source, now)).fetchone():
        return None
    # A later statement on the topic may contain an outcome which processing
    # has not seen yet. Suppress before deciding that a result is unknown.
    return None if _newer_topic_statement(connection, identity, session_id, heard_at) else (record, revision)


def _lock_private_history(connection, identity, session_id):
    session = lock_authorized_session(connection, identity, session_id)
    if session[5] or session[8] != 'private':
        raise ContactNotAuthorized()
    scope = (identity.app_id, *session[:3])
    policy = connection.execute('''SELECT read_enabled,write_enabled,policy_epoch FROM memory_pair_policies
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
    if not policy or not policy[0]:
        raise MemoryDisabled()
    return scope, policy, session[3]


def _read_current_outcome(connection, identity, session_id, scope, body):
    version = connection.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
    if version < body.get('min_version', 0):
        raise MinimumVersionUnavailable()
    now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
    return _read_outcome(connection, identity, session_id, scope, now, body), version


def read_plan_outcome(connection, identity, session_id, body):
    with connection.transaction():
        lock_current_identity(connection, identity)
        if 'memory.search' not in identity.permissions:
            raise ContactNotAuthorized()
        scope, policy, branch_rev = _lock_private_history(connection, identity, session_id)
        result, version = _read_current_outcome(connection, identity, session_id, scope, body)
        return {**result, 'stamp': {'version': version, 'policy_epoch': policy[2], 'branch_rev': branch_rev}}


def plan_followup(connection, identity, session_id, body):
    with connection.transaction():
        lock_current_identity(connection, identity)
        allowed = {'memory.plan_followup', 'memory.search'} <= identity.permissions
        if not allowed or identity.config.get('personal_plan_followup_v1') is not True:
            raise ContactNotAuthorized()
        scope, policy, _ = _lock_private_history(connection, identity, session_id)
        turn = body['turn_id']
        operation = body['op']
        if operation == 'outcome':
            result, _ = _read_current_outcome(connection, identity, session_id, scope, body)
            return {'status': 'none'} if result['status'] in ('unknown', 'partial') else result
        if operation == 'reply' and (not policy[1] or 'event.write' not in identity.permissions):
            raise ContactNotAuthorized()
        # Serialize reservations and attachments with source and record edits.
        connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if operation == 'claim':
            candidate = _candidate(connection, identity, session_id, scope, now)
            if not candidate:
                return {'status': 'none'}
            record, revision = candidate
            old = connection.execute('''SELECT attempt_id,record_rev,state,expires_at FROM memory_plan_followups
              WHERE (record_id,session_id,turn_id)=(%s,%s,%s)''', (record,session_id,turn)).fetchone()
            if old and old[1] == revision and old[2] == 'held' and old[3] > now:
                return {'status': 'held', 'attempt_id': old[0]}
            connection.execute('''DELETE FROM memory_plan_followups WHERE (record_id=%s OR (session_id,turn_id)=(%s,%s))
              AND state='held' AND expires_at<=%s''', (record,session_id,turn,now))
            attempt = new_id('followup')
            row = connection.execute('''INSERT INTO memory_plan_followups
              (record_id,record_rev,attempt_id,session_id,turn_id,state,expires_at)
              VALUES (%s,%s,%s,%s,%s,'held',%s) ON CONFLICT DO NOTHING RETURNING attempt_id''',
              (record,revision,attempt,session_id,turn,now+timedelta(seconds=5))).fetchone()
            return {'status': 'held', 'attempt_id': attempt} if row else {'status': 'none'}
        key = (body['attempt_id'],session_id,turn)
        reservation = connection.execute('''SELECT record_id,record_rev,state,expires_at FROM memory_plan_followups
          WHERE (attempt_id,session_id,turn_id)=(%s,%s,%s)''', key).fetchone()
        if not reservation:
            return {'status': 'none'}
        if operation == 'release' and reservation[2] == 'held':
            connection.execute('DELETE FROM memory_plan_followups WHERE attempt_id=%s', key[:1])
            return {'status': 'released'}
        if operation == 'issue' and reservation[2] == 'held' and reservation[3] > now:
            if _candidate(connection, identity, session_id, scope, now) != tuple(reservation[:2]):
                connection.execute('DELETE FROM memory_plan_followups WHERE attempt_id=%s', key[:1])
                return {'status': 'none'}
            connection.execute("UPDATE memory_plan_followups SET state='issued' WHERE attempt_id=%s", key[:1])
            return {'status': 'issued'}
        if operation == 'confirm' and reservation[2] in ('issued', 'delivered'):
            connection.execute("UPDATE memory_plan_followups SET state='delivered' WHERE attempt_id=%s", key[:1])
            return {'status': 'delivered'}
        if operation == 'reply' and reservation[2] == 'delivered':
            return _reply_to_question(connection, identity, session_id, key, reservation, body['reply'])
        return {'status': 'none'}
