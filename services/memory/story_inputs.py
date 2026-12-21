"""Scoped background work for factual statements about events."""
from services.memory.profile_evidence import _source, _valid_source


def enqueue(connection, identity, scope, session, source_id, source_rev, version, meta, data):
    if (identity.config.get('personal_stories_v1') is not True or session[5]
            or session[8] != 'private' or meta['role'] != 'user' or meta['speaker'] != scope[2]
            or meta['origin'] != 'conversation' or data['kind'] != 'message' or data['stage'] != 'final_input'):
        return
    # An invitation that opened a verified question is part of the exchange,
    # not a new assertion about the story the question refers to.
    connection.execute('''INSERT INTO memory_story_inputs
      (source_id,source_rev,app_id,tenant_id,user_id,persona_id,channel,branch,version)
      SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s WHERE NOT EXISTS (
        SELECT 1 FROM memory_event_sources s JOIN memory_story_questions q
          ON (q.session_id,q.turn_id)=(s.session_id,s.turn_id)
        WHERE s.service_id=%s AND %s=1 AND q.state IN ('issued','delivered')
      ) ON CONFLICT DO NOTHING''',
      (source_id, source_rev, *scope, session[7], session[6], version, source_id, source_rev))


def owner_input(connection, contact, source, rev):
    """Use the same provenance and live grant checks as profile extraction."""
    app, tenant, user, persona, channel, branch = contact
    row = _source(connection, app, tenant, user, source, rev)
    if (not _valid_source(row, user, rev) or not row[4] or not row[5]
            or (row[7], row[9], row[10], row[11], row[12]) != (persona, channel, 'private', '', branch)
            or 'inline' in row[2]):
        return None
    return row[2]
