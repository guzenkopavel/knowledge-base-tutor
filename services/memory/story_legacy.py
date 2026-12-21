"""Read proven links to legacy plans without copying their outcomes or permissions."""
from datetime import datetime

from services.memory.plan_followups import (
    _newer_topic_statement, _reply_has_delivered_question, _reply_outcome, _source_hits,
)


def legacy_facts(connection, identity, session_id, anchor):
    ref = anchor['evidence']['ref']
    row = connection.execute('''SELECT r.fact,f.session_id,f.turn_id,p.source_id,p.source_rev
      FROM memory_story_legacy_links l
      LEFT JOIN memory_records m ON (m.record_id,m.current_rev)=(l.record_id,l.record_rev) AND m.revoked_at IS NULL
      LEFT JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
      LEFT JOIN memory_plan_followups f ON (f.record_id,f.record_rev)=(m.record_id,m.current_rev)
        AND f.state='delivered'
      LEFT JOIN memory_plan_followup_replies p ON p.attempt_id=f.attempt_id
      WHERE (l.story_id,l.anchor_rev)=(%s,%s)''', (ref['id'], ref['rev'])).fetchone()
    if not row:
        return []
    plan, call, turn, source, rev = row
    if not plan:
        return None
    fields = []
    when = plan.get('when') or {}
    if plan.get('outcome') == 'cancelled':
        fields.append(_field('cancelled', 'отменено', anchor))
    elif plan.get('outcome') == 'moved':
        fields.append(_field('schedule', 'moved', anchor))
    elif when.get('precision') == 'day' and when.get('zone'):
        fields.append(_field('schedule', when['date'], anchor))
    if not source or plan.get('outcome') in ('cancelled', 'moved'):
        return fields
    hits = _source_hits(connection, identity, session_id, [(source, rev)])
    if not hits or not _reply_has_delivered_question(connection, call, turn, {'id': source, 'rev': rev}):
        return fields
    reply = hits[0]
    outcome = _reply_outcome(reply['text'])
    if not outcome or _newer_topic_statement(
            connection, identity, session_id, datetime.fromisoformat(reply['evidence']['at'])):
        return fields
    prop, value = {
        'good': ('impression', 'прошло хорошо'),
        'bad': ('impression', 'прошло плохо'),
        'cancelled': ('cancelled', 'отменено'),
        'waiting': ('expected_result', 'решение'),
    }[outcome]
    fields.insert(0, _field(prop, value, reply))
    return fields


def _field(property_name, value, source):
    ref = source['evidence']['ref']
    return {'property': property_name, 'value': value, 'basis': {'id': ref['id'], 'rev': ref['rev']},
            'quote': source['text'][:500]}
