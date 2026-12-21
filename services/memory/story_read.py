"""Read scoped story changes through the existing Memory source permissions."""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from services.memory.plan_followups import _lock_private_history, _source_hits
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.recall import recall_sources
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.story_legacy import legacy_facts


def lock_story_contact(connection, identity, session_id):
    lock_current_identity(connection, identity)
    if identity.config.get('personal_stories_v1') is not True or 'memory.search' not in identity.permissions:
        raise ContactNotAuthorized()
    scope, policy, branch_rev = _lock_private_history(connection, identity, session_id)
    row = connection.execute('SELECT channel,branch FROM memory_sessions WHERE session_id=%s',
                             (session_id,)).fetchone()
    return (*scope, *row), policy, branch_rev


def pending_updates(connection, contact, exclude=None):
    return connection.execute('''SELECT 1 FROM memory_story_inputs j
      JOIN memory_event_sources s ON s.service_id=j.source_id AND s.current_rev=j.source_rev
      WHERE (j.app_id,j.tenant_id,j.user_id,j.persona_id,j.channel,j.branch)=(%s,%s,%s,%s,%s,%s)
        AND j.status='pending' AND s.revoked_at IS NULL
        AND NOT (s.session_id=%s AND s.turn_id=%s)
        AND NOT EXISTS (SELECT 1 FROM memory_source_redactions r WHERE r.source_id=s.service_id)
      LIMIT 1''', (*contact, *(exclude or ('', '')))).fetchone() is not None


def current_story(connection, identity, session_id, story, purpose='direct_answer'):
    root = connection.execute('''SELECT title,anchor_rev,revision,start_revision,
        EXISTS (SELECT 1 FROM memory_story_legacy_links l
          WHERE (l.story_id,l.anchor_rev)=(s.story_id,s.anchor_rev))
      FROM memory_stories s WHERE story_id=%s''', (story,)).fetchone()
    # Do not expose a reference or any derived value when the anchor is unavailable.
    anchors = _source_hits(connection, identity, session_id, [(story, root[1])], purpose) if root else []
    if not anchors:
        return None
    rows = connection.execute('''SELECT property,value,quote,source_id,source_rev,
        question_id,question_rev,delivery_id,delivery_rev FROM (
      SELECT DISTINCT ON (property) property,value,quote,source_id,source_rev,
        question_id,question_rev,delivery_id,delivery_rev,revision
      FROM memory_story_changes WHERE story_id=%s AND revision>=%s ORDER BY property,revision DESC
      ) latest ORDER BY revision DESC,property''', (story, root[3])).fetchall()
    refs = list({(source, rev) for _, _, _, source, rev, *_ in rows})
    authorized = {(ref['id'], ref['rev']) for hit in _source_hits(connection, identity, session_id, refs, purpose)
                  if (ref := hit['evidence']['ref'])} if refs else set()
    facts = []
    for field, value, quote, source, rev, question, question_rev, delivery, delivery_rev in rows:
        # A retracted latest value is unknown until checked again. Older values
        # for that property cannot silently return as current.
        if (source, rev) not in authorized:
            continue
        if question and not _question_sources_current(connection, question, question_rev, delivery, delivery_rev):
            continue
        facts.append({'property': field, 'value': value, 'basis': {'id': source, 'rev': rev}, 'quote': quote})
    if root[4] and purpose == 'direct_answer':
        imported = legacy_facts(connection, identity, session_id, anchors[0])
        if imported is None and not rows:
            return None
        # A newer native value or a retraction takes precedence over the import.
        changed = {row[0] for row in rows}
        if imported and not changed & {'schedule', 'cancelled'}:
            facts.extend(fact for fact in imported if fact['property'] not in changed)
    return {'story_id': story, 'title': root[0], 'revision': root[2], 'coverage': 'complete', 'facts': facts}


def _question_sources_current(connection, question, question_rev, delivery, delivery_rev):
    rows = connection.execute('''SELECT s.service_id,s.current_rev FROM memory_event_sources s
      WHERE (s.service_id,s.current_rev) IN ((%s,%s),(%s,%s)) AND s.revoked_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM memory_source_redactions r WHERE r.source_id=s.service_id)
      FOR SHARE OF s''', (question, question_rev, delivery, delivery_rev)).fetchall()
    return len(rows) == 2


_CASE_ENDINGS = ('', 'а', 'е', 'и', 'о', 'у', 'ы', 'я', 'ю', 'ом', 'ем', 'ой', 'ей', 'ам', 'ям', 'ах', 'ях', 'ов', 'ев')


def _title_lookup(topic):
    # Snowball does not always put equal Russian noun forms in the same bucket.
    # Use exact surface forms of common case endings as an additional title match.
    words = re.findall(r'[а-я]{5,}', topic.lower().replace('ё', 'е'))
    if not 1 <= len(words) <= 5:
        return None
    terms = []
    for word in words:
        stems = {word, *(word[:-len(end)] for end in _CASE_ENDINGS[1:]
                         if word.endswith(end) and len(word)-len(end) >= 5)}
        forms = {stem + end for stem in stems for end in _CASE_ENDINGS}
        terms.append('(' + ' | '.join(sorted(forms)) + ')')
    return ' & '.join(terms)


def candidates(connection, identity, session_id, body, contact):
    if body.get('story_id'):
        return [body['story_id']]
    hits = recall_sources(connection, identity, session_id, {
        'lookup': {'query': body['topic']}, 'purpose': 'direct_answer', 'limit': 32,
        'view': {'mode': 'live'}, 'filters': {'area': 'relation', 'same_contact': True}
    })['hits']
    refs = [hit['evidence']['ref']['id'] for hit in hits if hit['kind'] == 'message']
    title_query = _title_lookup(body['topic'])
    found = connection.execute('''WITH matches AS (
      SELECT story_id, array_position(%s::text[], story_id) AS rank
        FROM memory_stories WHERE story_id=ANY(%s::text[])
      UNION ALL
      SELECT story_id, array_position(%s::text[], source_id)
        FROM memory_story_changes WHERE source_id=ANY(%s::text[])
      UNION ALL
      SELECT c.story_id,33 FROM memory_stories c
        JOIN memory_event_sources s ON s.service_id=c.story_id AND s.current_rev=c.anchor_rev
        JOIN memory_sessions m ON m.session_id=s.session_id
        WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,m.channel,s.branch)=(%s,%s,%s,%s,%s,%s)
          AND s.scene_key='' AND m.audience='private' AND s.revoked_at IS NULL
          AND to_tsvector('simple',replace(lower(c.title),'ё','е')) @@ to_tsquery('simple',%s)
      ) SELECT story_id FROM matches GROUP BY story_id ORDER BY min(rank),story_id LIMIT 4''',
      (refs, refs, refs, refs, *contact, title_query)).fetchall()
    return [row[0] for row in found]


def _scheduled_on(value, day, zone):
    try:
        if len(value) == 10:
            return date.fromisoformat(value) == day
        instant = datetime.fromisoformat(value)
        return instant.tzinfo is not None and instant.astimezone(zone).date() == day
    except (ValueError, OverflowError):
        return False


def _scheduled_stories(connection, identity, session_id, contact, period):
    zone = ZoneInfo(period['zone'])
    day = period['start'].astimezone(zone).date()
    # ISO timestamps can fall on a neighbouring day before zone conversion.
    # Find candidate IDs only. Reopen each through the ordinary source checks
    # so a move, correction or retraction never resurrects the earlier date.
    rows = connection.execute('''SELECT DISTINCT a.story_id
      FROM memory_event_sources s JOIN memory_sessions m ON m.session_id=s.session_id
      JOIN memory_stories a ON a.story_id=s.service_id AND a.anchor_rev=s.current_rev
      JOIN memory_story_changes c ON c.story_id=a.story_id AND c.revision>=a.start_revision
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,m.channel,s.branch)=(%s,%s,%s,%s,%s,%s)
        AND s.scene_key='' AND m.audience='private' AND s.revoked_at IS NULL
        AND c.property='schedule' AND left(c.value,10) BETWEEN %s AND %s
      LIMIT 33''', (*contact, (day-timedelta(days=1)).isoformat(), (day+timedelta(days=1)).isoformat())).fetchall()
    if len(rows) > 32:
        return None
    stories = []
    for (story_id,) in rows:
        story = current_story(connection, identity, session_id, story_id)
        if not story:
            continue
        facts = {f['property']: f['value'] for f in story['facts']}
        if {'cancelled', 'participation', 'result'} & facts.keys():
            continue
        if _scheduled_on(facts.get('schedule', ''), day, zone):
            stories.append(story)
            if len(stories) == 3:
                break
    return stories


def read_story(connection, identity, session_id, body):
    with connection.transaction():
        contact, policy, branch_rev = lock_story_contact(connection, identity, session_id)
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', contact[:3]).fetchone()[0]
        if version < body.get('min_version', 0):
            raise MinimumVersionUnavailable()
        stamp = {'version': version, 'policy_epoch': policy[2], 'branch_rev': branch_rev}
        excluded = (session_id, body['turn_id']) if body.get('turn_id') else None
        if body.get('scheduled'):
            stories = _scheduled_stories(connection, identity, session_id, contact, body['scheduled'])
        else:
            stories = []
            for story_id in candidates(connection, identity, session_id, body, contact):
                story = current_story(connection, identity, session_id, story_id)
                if story:
                    stories.append(story)
        if stories is None or pending_updates(connection, contact, excluded) or any(row['coverage'] == 'partial' for row in stories):
            return {'status': 'partial', 'stories': [], 'stamp': stamp}
        status = 'one' if len(stories) == 1 else 'many' if stories else 'none'
        return {'status': status, 'stories': stories[:3], 'stamp': stamp}
