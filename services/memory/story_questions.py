"""One private question at a time, with verifiable delivery and reply evidence."""
from datetime import date, datetime, timedelta

from services.memory.scope import ContactNotAuthorized
from services.memory.sessions import IdempotencyConflict, new_id
from services.memory.story_inputs import owner_input
from services.memory.story_read import (
    _question_sources_current, candidates, current_story, lock_story_contact, pending_updates,
)


def _goal(story, now):
    if not story or story['coverage'] != 'complete':
        return None
    facts = {part['property']: part['value'] for part in story['facts']}
    if facts.get('initiative') != 'allow' or 'cancelled' in facts:
        return None
    if 'expected_result' in facts and not {'result', 'result_received'} & facts.keys():
        return 'result'
    if 'participation' not in facts and 'schedule' in facts:
        try:
            target = date.fromisoformat(facts['schedule'])
        except ValueError:
            return None
        if now.date() - timedelta(days=21) <= target < now.date():
            return 'participation'
    return None


def _question(goal):
    return {'participation': 'Удалось поучаствовать?', 'result': 'Уже известно, чем всё закончилось?'}[goal]


def _event(connection, session_id, ref):
    return connection.execute('''SELECT s.seq,s.turn_id,r.event FROM memory_event_sources s
      JOIN memory_event_revisions r ON
        (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
        =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
      WHERE s.session_id=%s AND (s.service_id,s.current_rev)=(%s,%s) AND s.revoked_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
      FOR SHARE OF s''', (session_id, ref['id'], ref['rev'])).fetchone()


def story_question(connection, identity, session_id, body):
    with connection.transaction():
        contact, policy, _ = lock_story_contact(connection, identity, session_id)
        if 'memory.plan_followup' not in identity.permissions or not policy[1]:
            raise ContactNotAuthorized()
        connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', contact[:3]).fetchone()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if body['op'] == 'claim':
            return _claim(connection, identity, session_id, body, contact, now)
        row = connection.execute('''SELECT story_id,story_rev,goal,state,expires_at,question_text,
          question_id,question_rev,delivery_id,delivery_rev,delivery_at FROM memory_story_questions
          WHERE (session_id,attempt_id,turn_id)=(%s,%s,%s) FOR UPDATE''',
                                 (session_id, body['attempt_id'], body['turn_id'])).fetchone()
        if not row:
            return {'status': 'none'}
        if body['op'] == 'release' and row[3] == 'held':
            connection.execute('DELETE FROM memory_story_questions WHERE attempt_id=%s', (body['attempt_id'],))
            return {'status': 'released'}
        if body['op'] == 'issue' and row[3] == 'held' and row[4] > now:
            story = current_story(connection, identity, session_id, row[0], 'initiative')
            if not story or story['revision'] != row[1] or _goal(story, now) != row[2]:
                return {'status': 'none'}
            if pending_updates(connection, contact, (session_id, body['turn_id'])):
                return {'status': 'none'}
            connection.execute("UPDATE memory_story_questions SET state='issued' WHERE attempt_id=%s",
                               (body['attempt_id'],))
            return {'status': 'issued'}
        if body['op'] == 'confirm' and row[3] in ('issued', 'delivered'):
            return _confirm(connection, session_id, body, row)
        return {'status': 'none'}


def _claim(connection, identity, session_id, body, contact, now):
    if pending_updates(connection, contact, (session_id, body['turn_id'])):
        return {'status': 'none'}
    stories = candidates(connection, identity, session_id, body, contact)
    stories = [story for sid in stories
               if (story := current_story(connection, identity, session_id, sid, 'initiative'))]
    if len(stories) != 1 or not (goal := _goal(story := stories[0], now)):
        return {'status': 'none'}
    story_id = story['story_id']
    legacy = connection.execute('''SELECT 1 FROM memory_plan_followups f
      JOIN memory_record_basis b ON (b.record_id,b.record_rev)=(f.record_id,f.record_rev)
      WHERE b.source_id=%s AND (f.state<>'held' OR f.expires_at>%s) LIMIT 1''', (story_id, now)).fetchone()
    if legacy:
        return {'status': 'none'}
    connection.execute('''DELETE FROM memory_story_questions WHERE (story_id=%s OR session_id=%s)
      AND state='held' AND expires_at<=%s''', (story_id, session_id, now))
    existing = connection.execute('''SELECT attempt_id,question_text FROM memory_story_questions
      WHERE (story_id,story_rev,session_id,turn_id,goal)=(%s,%s,%s,%s,%s) AND state='held' ''',
                                  (story_id, story['revision'], session_id, body['turn_id'], goal)).fetchone()
    if existing:
        return {'status': 'held', 'attempt_id': existing[0], 'question': existing[1]}
    question = _question(goal)
    saved = connection.execute('''INSERT INTO memory_story_questions
      (attempt_id,story_id,story_rev,session_id,turn_id,goal,state,expires_at,question_text)
      VALUES (%s,%s,%s,%s,%s,%s,'held',%s,%s) ON CONFLICT DO NOTHING RETURNING attempt_id''',
                               (new_id('storyq'), story_id, story['revision'], session_id, body['turn_id'],
                                goal, now + timedelta(seconds=5), question)).fetchone()
    return {'status': 'held', 'attempt_id': saved[0], 'question': question} if saved else {'status': 'none'}


def _confirm(connection, session_id, body, row):
    question, delivery = body['question'], body['delivery']
    if row[3] == 'delivered':
        if row[6:10] != (question['id'], question['rev'], delivery['id'], delivery['rev']):
            raise IdempotencyConflict()
        return {'status': 'delivered'}
    generated, delivered = _event(connection, session_id, question), _event(connection, session_id, delivery)
    if not generated or not delivered or generated[1] != body['turn_id'] or delivered[1] != generated[1]:
        return {'status': 'none'}
    g, d = generated[2], delivered[2]
    data = d['data']
    start, end = body['start'], body['end']
    mode = {'text': 'shown', 'voice': 'played'}.get(g['meta']['modality'])
    if (g['meta']['role'] != 'agent' or d['meta']['role'] != 'agent' or not mode
            or g['meta']['modality'] != d['meta']['modality']
            or g['data'].get('stage') != 'generated' or data.get('kind') != 'delivery'
            or data.get('target', {}).get('id') != question['id']
            or data['target']['rev'] != question['rev'] or data['confirmed'] != mode
            or data['prefix_chars'] < end or g['data']['text'][start:end] != row[5]):
        return {'status': 'none'}
    connection.execute('''UPDATE memory_story_questions SET state='delivered',question_id=%s,question_rev=%s,
      delivery_id=%s,delivery_rev=%s,delivery_at=%s WHERE attempt_id=%s''',
                       (question['id'], question['rev'], delivery['id'], delivery['rev'],
                        d['meta']['at'], body['attempt_id']))
    return {'status': 'delivered'}


def story_reply(connection, identity, session_id, body):
    with connection.transaction():
        contact, policy, _ = lock_story_contact(connection, identity, session_id)
        if not policy[1] or not {'event.write', 'memory.plan_followup'} <= identity.permissions:
            raise ContactNotAuthorized()
        connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', contact[:3]).fetchone()
        question = connection.execute('''SELECT q.turn_id,q.story_id,q.story_rev,q.question_id,q.question_rev,
          q.delivery_id,q.delivery_rev,q.delivery_at,c.revision FROM memory_story_questions q
          JOIN memory_stories c USING(story_id) WHERE q.attempt_id=%s AND q.session_id=%s AND q.state='delivered'
          FOR SHARE OF q,c''', (body['attempt_id'], session_id)).fetchone()
        ref = body['reply']
        if not question or not _question_sources_current(connection, *question[3:7]):
            return {'status': 'none'}
        event = _event(connection, session_id, ref)
        if not event or not owner_input(connection, contact, ref['id'], ref['rev']):
            return {'status': 'none'}
        stored = connection.execute('''SELECT source_id,source_rev FROM memory_story_replies WHERE attempt_id=%s''',
                                    (body['attempt_id'],)).fetchone()
        if stored:
            if stored != (ref['id'], ref['rev']):
                raise IdempotencyConflict()
            return {'status': 'accepted'}
        if question[2] != question[8]:
            return {'status': 'none'}
        delivery = _event(connection, session_id, {'id': question[5], 'rev': question[6]})
        if not delivery or delivery[0] >= event[0]:
            return {'status': 'none'}
        at = datetime.fromisoformat(event[2]['meta']['at'])
        if not question[7] <= at <= question[7] + timedelta(seconds=180) or event[1] == question[0]:
            return {'status': 'none'}
        first = connection.execute('''SELECT s.service_id FROM memory_event_sources s JOIN memory_event_revisions r ON
          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
          =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
          WHERE s.session_id=%s AND s.seq>%s AND r.event->'meta'->>'role'='user'
            AND r.event->'data'->>'stage'='final_input' ORDER BY s.seq LIMIT 1''',
                                   (session_id, delivery[0])).fetchone()
        if not first or first[0] != ref['id']:
            return {'status': 'none'}
        connection.execute('''INSERT INTO memory_story_replies(attempt_id,source_id,source_rev)
          VALUES (%s,%s,%s)''', (body['attempt_id'], ref['id'], ref['rev']))
        connection.execute('''UPDATE memory_story_inputs SET status='pending',lease=NULL,lease_until='-infinity'
          WHERE (source_id,source_rev)=(%s,%s)''', (ref['id'], ref['rev']))
        return {'status': 'accepted'}
