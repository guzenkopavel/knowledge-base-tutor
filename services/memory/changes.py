"""Version-ordered, authorized change pages with invalidatable snapshots."""
from datetime import datetime
import hashlib
import json

from services.memory.events import StaleContext
from services.memory.packets import grant_fingerprint
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.sessions import new_id
from services.memory.temporal_records import temporal_hits


def _digest(body):
    # Pagination size and minimum barrier can be changed; the selection cannot.
    selection = {'lookup':body['lookup'],'purpose':body['purpose'],
                 'filters':body.get('filters'),'turn_id':body.get('turn_id'),
                 'since_version':body['view']['since_version']}
    raw = json.dumps(selection,sort_keys=True,separators=(',',':'),
                     default=lambda v:v.isoformat() if isinstance(v,datetime) else str(v))
    return hashlib.sha256(raw.encode()).digest()


def changes_page(connection, identity, session_id, session, body, scope, stamp, now, with_evidence=False,
                 *, pinned=None, return_positions=False):
    since = body['view']['since_version']
    if since > stamp['version']:
        raise MinimumVersionUnavailable()
    digest = _digest(body)
    fingerprint = grant_fingerprint(connection,identity,scope)
    after = (since,'')
    cursor = body['view'].get('cursor')
    if pinned is not None:
        as_of,expires,after=pinned
    elif cursor:
        row = connection.execute('''SELECT app_id,tenant_id,user_id,persona_id,principal,credential_digest,
          session_id,config_revision,version,policy_epoch,branch_rev,grant_fingerprint,request_digest,
          as_of,expires_at,after_version,after_record_id FROM memory_changes_cursors
          WHERE cursor_id=%s FOR SHARE''',(cursor,)).fetchone()
        expected = scope + (identity.principal,identity.credential_digest,session_id,identity.config_revision,
                           stamp['version'],stamp['policy_epoch'],stamp['branch_rev'],fingerprint,digest)
        if not row or tuple(row[:13]) != expected or now >= row[14]:
            raise StaleContext()
        as_of,expires,after = row[13],row[14],(row[15],row[16])
    else:
        as_of = now
        # The same clock boundaries that expire a context also expire a page.
        from services.memory.context import _boundaries
        upcoming = [r[0] for r in connection.execute('''SELECT r.fact FROM memory_records m
          JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
          WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s) AND m.revoked_at IS NULL
            AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))''',
          scope+(session[5],session[6])).fetchall()]
        expires = _boundaries(now,identity.config.get('timezone'),[],upcoming)
    limit = body.get('limit',25)
    selected, position = [], after
    while len(selected) <= limit:
        rows = connection.execute('''SELECT * FROM (SELECT 'r:'||m.record_id AS position, 'record' AS item_type,
          m.record_id AS item_id,r.rev,m.area,r.fact,r.revised_at,m.initiative,ch.change_version
          FROM memory_records m JOIN LATERAL (
            SELECT rev,fact,memory_knowledge_time(v.commit_transaction) AS revised_at,version FROM memory_record_revisions v
            WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s ORDER BY v.rev DESC LIMIT 1
          ) r ON true
          CROSS JOIN LATERAL (
            SELECT GREATEST(r.version,COALESCE(MAX(ev.version),0)) AS change_version
            FROM memory_event_condition_targets ct
            JOIN memory_records target ON target.record_id=ct.target_record_id AND target.revoked_at IS NULL
            JOIN LATERAL (
              SELECT version FROM memory_record_revisions tr
              WHERE tr.record_id=target.record_id AND memory_knowledge_time(tr.commit_transaction)<=%s
              ORDER BY tr.rev DESC LIMIT 1
            ) ev ON true
            WHERE ct.record_id=m.record_id AND ct.record_rev=r.rev
          ) ch WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
            AND m.revoked_at IS NULL AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))
          UNION ALL
          SELECT 's:'||s.service_id, 'source', s.service_id, r.source_rev,
            CASE WHEN s.scene_key='' THEN 'relation' ELSE 'scene' END,
            NULL::jsonb, memory_knowledge_time(r.commit_transaction), NULL::text,
            GREATEST(v.version,COALESCE(delivery.version,0))
          FROM memory_event_sources s JOIN LATERAL (
            SELECT er.* FROM memory_event_revisions er
            WHERE (er.app_id,er.tenant_id,er.user_id,er.persona_id,er.principal,er.scene_key,er.branch,er.source_id)
              =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
              AND memory_knowledge_time(er.commit_transaction)<=%s ORDER BY er.source_rev DESC LIMIT 1
          ) r ON true
          JOIN memory_source_versions v ON (v.source_id,v.source_rev)=(s.service_id,r.source_rev)
          LEFT JOIN LATERAL (
            SELECT max(dv.version) AS version FROM memory_source_dependencies d
            JOIN memory_event_sources ds ON ds.service_id=d.derived_id AND ds.revoked_at IS NULL
            JOIN memory_event_revisions dr ON
              (dr.app_id,dr.tenant_id,dr.user_id,dr.persona_id,dr.principal,dr.scene_key,dr.branch,dr.source_id,dr.source_rev)
              =(ds.app_id,ds.tenant_id,ds.user_id,ds.persona_id,ds.principal,ds.scene_key,ds.branch,ds.source_id,ds.current_rev)
            JOIN memory_source_versions dv ON (dv.source_id,dv.source_rev)=(ds.service_id,dr.source_rev)
            WHERE d.basis_id=s.service_id AND d.basis_rev=r.source_rev AND memory_knowledge_time(dr.commit_transaction)<=%s
              AND dr.event->'data'->>'kind'='delivery'
          ) delivery ON true
          WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s)
            AND s.revoked_at IS NULL AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
            AND r.event->'data'->>'kind'='message'
            AND r.event->'data'->>'stage' IN ('final_input','generated')
          ) candidates WHERE change_version>%s AND (change_version,position)>(%s,%s)
          ORDER BY change_version,position LIMIT 128''',
          (as_of,as_of)+scope+(session[5],session[6],as_of,as_of)+scope+
          (session[5],session[6],since,position[0],position[1])).fetchall()
        if not rows:
            break
        # A sparse filter can require arbitrarily many candidate pages. Bound
        # the work by the snapshot's actual validity, not by its row count.
        if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= expires:
            raise StaleContext()
        position = (rows[-1][8],rows[-1][0])
        for item_position,item_type,item_id,rev,area,fact,revised_at,initiative,version in rows:
            if item_type == 'record':
                result = temporal_hits(connection,identity,session_id,session,body | {'limit':1},
                    scope,as_of,as_of,[(item_id,rev,area,fact,revised_at,initiative,version)],
                    False,with_evidence)
            else:
                result = _source_hit(connection,identity,session_id,body,item_id,rev,as_of,with_evidence)
            if result:
                selected.append(((version,item_position),result[0]))
            if len(selected)>limit:
                break
        if len(rows)<128:
            break
    if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= expires:
        raise StaleContext()
    if return_positions:
        return selected
    next_cursor = None
    if len(selected)>limit:
        last_position = selected[limit-1][0]
        next_cursor = new_id('cur')
        connection.execute('''INSERT INTO memory_changes_cursors
          (cursor_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,config_revision,
           version,policy_epoch,branch_rev,grant_fingerprint,request_digest,as_of,expires_at,after_version,after_record_id)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
          (next_cursor,)+scope+(identity.principal,identity.credential_digest,session_id,identity.config_revision,
          stamp['version'],stamp['policy_epoch'],stamp['branch_rev'],fingerprint,digest,as_of,expires,*last_position))
    return [item[1] for item in selected[:limit]],next_cursor,as_of,expires


def _source_hit(connection, identity, session_id, body, source_id, rev, as_of, with_evidence):
    from services.memory.recall import recall_sources
    filters = body.get('filters') or {}
    if filters.get('kinds'):
        return []
    refs = body['lookup'].get('by_refs')
    if refs is not None and not any(ref['id']==source_id and ref['rev']==rev for ref in refs):
        return []
    result = recall_sources(connection, identity, session_id, {
        'lookup': {'by_refs':[{'id':source_id,'rev':rev}]}, 'purpose':body['purpose'],
        'filters':filters, 'view':{'mode':'known','known_at':as_of}, 'limit':1})['hits']
    if result and body['lookup'].get('query'):
        from services.memory.lexical_query import lexical_query
        matches = connection.execute('''SELECT to_tsvector('russian'::regconfig,%s)
          @@ websearch_to_tsquery('russian'::regconfig,%s)''',
          (result[0]['text'],lexical_query(body['lookup']['query']))).fetchone()[0]
        if not matches:
            return []
    if with_evidence and result:
        return [(result[0],[result[0]['evidence']],None)]
    return result
