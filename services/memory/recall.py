"""PostgreSQL source search with current authorization and revocation barriers."""
from datetime import datetime
from itertools import chain, islice
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.memory.described_time import matches_description
from services.memory.events import MemoryDisabled, StaleContext
from services.memory.packets import checked_anchor, grant_fingerprint
from services.memory.policies import lock_authorized_session
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.scope import ContactNotAuthorized, lock_current_identity


class RecallConfigurationUnavailable(Exception):
    pass


class InvalidRecallTime(Exception):
    pass


def _fused_references(lexical, semantic):
    scores = {}
    for ranking in (lexical, semantic):
        seen = set()
        for rank, ref in enumerate(ranking, start=1):
            key = (ref['id'], ref['rev'])
            if key not in seen:
                scores[key] = scores.get(key, 0) + 1 / (60 + rank)
                seen.add(key)
    ranked = sorted(scores, key=lambda key: (-scores[key], key))
    return [{'id': ref, 'rev': rev} for ref, rev in ranked]


def _candidate_refs(connection, query, parameters, description=None):
    """Stream ranked candidates without an arbitrary cutoff or a full result in memory."""
    with connection.cursor(name='recall_' + uuid4().hex) as cursor:
        cursor.execute(query, parameters)
        while batch := cursor.fetchmany(128):
            for row in batch:
                if description and not matches_description(row[3], row[4], description):
                    continue
                yield {'id': row[0], 'rev': row[1]}


def _check_anchor_expiry(connection, anchor):
    if anchor and connection.execute('SELECT clock_timestamp()').fetchone()[0] >= anchor[1]:
        raise StaleContext()


def recall_sources(connection, identity, session_id, body, semantic_documents=(), vector_refs=()):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        if body.get('min_version') is not None and version < body['min_version']:
            raise MinimumVersionUnavailable()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        stamp = {'version': version, 'policy_epoch': policy[1], 'branch_rev': branch_rev}
        anchor = None
        if body.get('anchor_packet_id'):
            fingerprint = grant_fingerprint(connection, identity, scope)
            anchor = checked_anchor(connection, identity, session_id, body, scope, stamp, fingerprint, now)
            now = anchor[0]
            from services.memory.packets import anchored_vector_refs
            cached=anchored_vector_refs(connection,body['anchor_packet_id'],body['lookup'].get('query'))
            if cached is not None:
                vector_refs=cached
        # An older anchored packet may contain semantic candidates for this
        # exact query. They cannot override explicit websearch constraints.
        from services.memory.lexical_query import has_websearch_constraints
        if has_websearch_constraints(body['lookup'].get('query')):
            semantic_documents, vector_refs = (), ()
        filters = body.get('filters') or {}
        private_contact = filters.get('same_contact') is True
        semantic_only = private_contact and filters.get('semantic_only') is True
        hybrid = private_contact and filters.get('hybrid') is True
        current_session = session_id if private_contact and filters.get('current_session') is True else None
        if private_contact and (scene or session[8] != 'private'):
            raise ContactNotAuthorized()
        if private_contact:
            semantic_documents = ()
            if not semantic_only and not hybrid:
                vector_refs = ()
        contact_params = (private_contact, session[7], session[8], scene, branch)
        requested_view = body.get('view') or ({'mode': 'known', 'known_at': filters['known_at']}
                                               if filters.get('known_at') else {'mode': 'live'})
        known_at = requested_view.get('known_at', now)
        if known_at > now:
            raise InvalidRecallTime()
        change_page = None
        if requested_view['mode'] == 'changes':
            from services.memory.changes import changes_page
            change_page = changes_page(connection,identity,session_id,session,body,scope,stamp,now)
            now = known_at = change_page[2]
        zone_name = identity.config.get('timezone')
        if zone_name is not None:
            try:
                if not isinstance(zone_name, str):
                    raise ValueError()
                local_date = now.astimezone(ZoneInfo(zone_name)).date().isoformat()
            except (ZoneInfoNotFoundError, ValueError):
                raise RecallConfigurationUnavailable() from None
        else:
            local_date = None
        from services.memory.contact import previous_contact
        contact = previous_contact(connection, identity, session_id, session, body | {'view':requested_view},
                                   scope, known_at, now)
        if change_page is not None:
            clock = {'as_of':now.isoformat(),'known_at':now.isoformat(),'zone':zone_name,
                     'local_date':local_date,'view':requested_view,'previous_contact_at':contact,'precision':'second'}
            _check_anchor_expiry(connection, anchor)
            return {'stamp':stamp,'hits':change_page[0],'next_cursor':change_page[1],
                    'coverage':{'observation':'unknown_gaps','facts':'partial','pending':True},'clock':clock}
        if requested_view['mode'] in ('at','between'):
            from services.memory.temporal_records import temporal_hits
            hits = temporal_hits(connection,identity,session_id,session,body,scope,known_at,now)
            view = {key:(value.isoformat() if isinstance(value,datetime) else value)
                    for key,value in requested_view.items()}
            clock = {'as_of':now.isoformat(),'known_at':known_at.isoformat(),'zone':zone_name,
                     'local_date':local_date,'view':view,'previous_contact_at':contact,'precision':'second'}
            _check_anchor_expiry(connection, anchor)
            return {'stamp':stamp,'hits':hits,'coverage':{'observation':'unknown_gaps',
                    'facts':'partial','pending':True},'clock':clock}
        if requested_view['mode'] == 'live' and filters.get('kinds'):
            # Typed search returns records, not untyped matching messages. Reopen
            # every basis and condition under the current authorization barrier.
            from services.memory.temporal_records import temporal_hits
            typed_body = body | {'view':requested_view}
            hits = temporal_hits(connection,identity,session_id,session,typed_body,scope,known_at,now)
            seen_records = {(hit['record_id'],hit['record_rev']) for hit in hits}
            if 'query' in body['lookup'] and len(hits) < body.get('limit',25):
                candidates = list(vector_refs[:64])
                if semantic_documents and not anchor:
                    banks = [pair[0] for pair in semantic_documents[:64]]
                    documents = [pair[1] for pair in semantic_documents[:64]]
                    rows = connection.execute('''SELECT j.source_id,j.source_rev,j.job_id
                      FROM unnest(%s::text[],%s::text[]) WITH ORDINALITY AS h(bank,document,ord)
                      JOIN memory_engine_jobs j ON (j.bank_id,j.document_id)=(h.bank,h.document)
                      JOIN memory_event_sources s ON s.service_id=j.source_id
                      WHERE (j.app_id,j.tenant_id,j.user_id,j.persona_id)=(%s,%s,%s,%s)
                        AND j.status='published' AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
                      ORDER BY h.ord LIMIT 64''',(banks,documents)+scope+(scene,branch)).fetchall()
                    from services.memory.engine_queue import published_authority_current
                    candidates.extend({'id':source,'rev':rev} for source,rev,job in rows
                                      if published_authority_current(connection,job))
                for offset in range(0,len(candidates),32):
                    matching = temporal_hits(connection,identity,session_id,session,
                        typed_body | {'lookup':{'by_refs':candidates[offset:offset+32]}, 'limit':32},
                        scope,known_at,now)
                    for hit in matching:
                        key = (hit['record_id'],hit['record_rev'])
                        if key not in seen_records:
                            hits.append(hit)
                            seen_records.add(key)
                        if len(hits) >= body.get('limit',25):
                            break
                    if len(hits) >= body.get('limit',25):
                        break
            clock = {'as_of':now.isoformat(),'known_at':known_at.isoformat(),'zone':zone_name,
                     'local_date':local_date,'view':requested_view,'previous_contact_at':contact,'precision':'second'}
            _check_anchor_expiry(connection, anchor)
            return {'stamp':stamp,'hits':hits,'coverage':{'observation':'unknown_gaps',
                    'facts':'partial','pending':True},'clock':clock}
        hits, seen = [], set()
        if requested_view['mode'] == 'known' and ('query' in body['lookup'] or filters.get('kinds')):
            # Knowledge-time queries must search the revision of a fact known
            # at the cutoff, not only the words of its supporting utterance.
            # Exact-reference reopening below intentionally stays source-only:
            # temporal_hits uses it to reauthorize every historical basis.
            from services.memory.temporal_records import temporal_hits
            hits = temporal_hits(connection, identity, session_id, session,
                                 body | {'view': requested_view}, scope, known_at, now,
                                 fact_only=not bool(filters.get('kinds')))
            seen.update((hit['evidence']['ref']['id'], hit['evidence']['ref']['rev']) for hit in hits)
        candidate_refs = None
        if 'by_refs' in body['lookup']:
            references = body['lookup']['by_refs']
        elif semantic_only:
            references = vector_refs[:64]
        else:
            # Candidates are scoped and redacted before ranking. Index only final input
            # and form text: an undelivered generation must never influence a hit.
            query_parser = 'plainto_tsquery' if private_contact else 'websearch_to_tsquery'
            description = filters if filters.get('visit') or filters.get('described') else None
            fields = ", r.event->'data'->>'text', (r.event->'meta'->>'at')::timestamptz" if description else ''
            query = f'''SELECT s.service_id,r.source_rev,
                ts_rank_cd(to_tsvector('russian'::regconfig,
                  CASE WHEN r.event ? 'inline' THEN coalesce(r.event->'inline'->>'text','')
                       WHEN r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'
                         THEN coalesce(r.event->'data'->>'text','') ELSE '' END),
                  {query_parser}('russian'::regconfig,%s)) AS rank{fields}
              FROM memory_event_sources s JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                 = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,r.source_rev)
              JOIN memory_sessions original ON original.session_id=s.session_id
              JOIN memory_scope_grants g ON
                (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                 = (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
                    original.audience,original.scene_key,original.branch,%s)
              WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s) AND s.revoked_at IS NULL
                AND (NOT %s OR (original.channel,original.audience,original.scene_key,original.branch)=(%s,%s,%s,%s))
                AND s.session_id=coalesce(%s,s.session_id)
                AND (NOT %s OR (r.event->'meta'->>'speaker'=%s AND r.event->'meta'->>'origin'='conversation'
                  AND r.event->'data'->>'stage'='final_input'
                  AND (r.event->'meta'->>'at')::timestamptz >= coalesce(%s,'-infinity'::timestamptz)
                  AND (r.event->'meta'->>'at')::timestamptz < coalesce(%s,'infinity'::timestamptz)))
                AND memory_knowledge_time(r.commit_transaction)<=%s AND NOT EXISTS (SELECT 1 FROM memory_event_revisions newer
                  WHERE (newer.app_id,newer.tenant_id,newer.user_id,newer.persona_id,newer.principal,newer.scene_key,newer.branch,newer.source_id)
                    =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
                    AND newer.source_rev>r.source_rev AND memory_knowledge_time(newer.commit_transaction)<=%s)
                AND (r.event ? 'inline' OR (r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'))
                AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
                AND NOT EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                  AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s)))
                AND NOT EXISTS (SELECT 1 FROM memory_record_basis old JOIN memory_records m ON m.record_id=old.record_id
                  WHERE old.source_id=s.service_id AND old.source_rev=r.source_rev AND m.revoked_at IS NULL
                    AND old.record_rev < coalesce((SELECT max(v.rev) FROM memory_record_revisions v
                        WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s),0) AND NOT EXISTS
                      (SELECT 1 FROM memory_record_basis current WHERE current.record_id=m.record_id
                       AND current.record_rev=(SELECT max(v.rev) FROM memory_record_revisions v
                         WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s) AND current.source_id=old.source_id
                       AND current.source_rev=old.source_rev))
                AND to_tsvector('russian'::regconfig,
                  CASE WHEN r.event ? 'inline' THEN coalesce(r.event->'inline'->>'text','')
                       WHEN r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'
                         THEN coalesce(r.event->'data'->>'text','') ELSE '' END)
                    @@ {query_parser}('russian'::regconfig,%s)
              ORDER BY rank DESC,s.service_id FOR SHARE OF s,g'''
            from services.memory.lexical_query import lexical_query
            lexical = lexical_query(body['lookup']['query'])
            candidate_refs = _candidate_refs(connection, query,
              (lexical,identity.principal) + scope + contact_params + (current_session,private_contact,user,
                  filters.get('event_from'),filters.get('event_before'),known_at,known_at,scene,branch,
                  scene,branch,known_at,known_at,lexical),
              description)
            references = candidate_refs
            if hybrid and vector_refs:
                references = _fused_references(islice(candidate_refs, 32), vector_refs[:32])
                candidate_refs.close()
                candidate_refs = None
            elif requested_view['mode'] == 'live':
                references = chain(references, vector_refs[:64])
            if requested_view['mode'] == 'live' and semantic_documents:
                # Engine IDs are only hints. Scope and publication are checked
                # again here, followed by the ordinary per-source checks below.
                banks = [pair[0] for pair in semantic_documents[:64]]
                documents = [pair[1] for pair in semantic_documents[:64]]
                candidates = connection.execute('''SELECT j.source_id,j.source_rev,j.job_id
                  FROM unnest(%s::text[],%s::text[]) WITH ORDINALITY AS h(bank,document,ord)
                  JOIN memory_engine_jobs j ON (j.bank_id,j.document_id)=(h.bank,h.document)
                  JOIN memory_event_sources s ON s.service_id=j.source_id
                  WHERE (j.app_id,j.tenant_id,j.user_id,j.persona_id)=(%s,%s,%s,%s)
                    AND j.status='published' AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
                  ORDER BY h.ord LIMIT 64''', (banks,documents)+scope+(scene,branch)).fetchall()
                from services.memory.engine_queue import published_authority_current
                references = chain(references, ({'id':source,'rev':rev} for source,rev,job in candidates
                                                if published_authority_current(connection,job)))
        # Untyped messages cannot satisfy a filter on fact kinds. The matching
        # historical fact path above has already reopened each source by ref.
        source_refs = () if requested_view['mode'] == 'known' and filters.get('kinds') else references
        for ref in source_refs if len(hits) < body.get('limit', 25) else ():
            identifier = (ref['id'], ref['rev'])
            if identifier in seen:
                continue
            seen.add(identifier)
            row = connection.execute('''SELECT s.scene_key,s.branch,s.source_kind,r.event,memory_knowledge_time(r.commit_transaction),s.session_id
              FROM memory_event_sources s JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                 = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,r.source_rev)
              JOIN memory_sessions original ON original.session_id=s.session_id
              JOIN memory_scope_grants g ON
                (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                 = (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
                    original.audience,original.scene_key,original.branch,%s)
              WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s)
                AND (NOT %s OR (original.channel,original.audience,original.scene_key,original.branch)=(%s,%s,%s,%s))
                AND s.session_id=coalesce(%s,s.session_id)
                AND s.service_id=%s AND r.source_rev=%s AND s.revoked_at IS NULL AND memory_knowledge_time(r.commit_transaction)<=%s
                AND NOT EXISTS (SELECT 1 FROM memory_event_revisions newer
                  WHERE (newer.app_id,newer.tenant_id,newer.user_id,newer.persona_id,newer.principal,newer.scene_key,newer.branch,newer.source_id)
                    =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
                    AND newer.source_rev>r.source_rev AND memory_knowledge_time(newer.commit_transaction)<=%s)
                AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
                AND NOT EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                  AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s)))
                AND NOT EXISTS (SELECT 1 FROM memory_record_basis old JOIN memory_records m ON m.record_id=old.record_id
                  WHERE old.source_id=s.service_id AND old.source_rev=r.source_rev AND m.revoked_at IS NULL
                    AND old.record_rev < coalesce((SELECT max(v.rev) FROM memory_record_revisions v
                        WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s),0) AND NOT EXISTS
                      (SELECT 1 FROM memory_record_basis current WHERE current.record_id=m.record_id
                       AND current.record_rev=(SELECT max(v.rev) FROM memory_record_revisions v
                         WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s) AND current.source_id=old.source_id
                       AND current.source_rev=old.source_rev))
              FOR SHARE OF s,g''', (identity.principal,) + scope + contact_params +
              (current_session, ref['id'], ref['rev'], known_at, known_at, scene, branch, scene, branch, known_at, known_at)).fetchone()
            if not row:
                continue
            if body['purpose'] == 'initiative' and connection.execute('''WITH RECURSIVE ancestors(id) AS (
                  SELECT %s::text UNION SELECT d.basis_id FROM memory_source_dependencies d
                  JOIN ancestors a ON d.derived_id=a.id
                ) SELECT 1 FROM memory_record_basis b JOIN memory_records m ON m.record_id=b.record_id
                JOIN memory_record_revisions current ON (current.record_id,current.rev)=(m.record_id,m.current_rev)
                WHERE b.source_id IN (SELECT id FROM ancestors) AND m.initiative='deny' AND m.revoked_at IS NULL
                  AND (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
                  AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))
                  AND (NOT (current.fact ? 'effective_at') OR (current.fact->>'effective_at')::timestamptz<=%s)
                  AND (NOT (current.fact ? 'effective_until') OR (current.fact->>'effective_until')::timestamptz>%s)
                LIMIT 1''', (ref['id'],) + scope + (scene, branch, now, now)).fetchone():
                continue
            source_scene, _, kind, event, recorded_at, source_session = row
            area = 'scene' if source_scene else 'relation'
            if filters.get('area') and filters['area'] != area:
                continue
            if kind == 'inline':
                meta = event['inline']
                text = meta['text']
            else:
                meta, data = event['meta'], event['data']
                if data['kind'] != 'message':
                    continue
                text = data['text']
                if data['stage'] == 'generated':
                    prefix = connection.execute('''SELECT max((r.event->'data'->>'prefix_chars')::integer)
                      FROM memory_source_dependencies d JOIN memory_event_sources s ON s.service_id=d.derived_id
                      JOIN memory_event_revisions r ON
                        (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                         = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                      WHERE d.basis_id=%s AND d.basis_rev=%s AND s.session_id=%s AND s.revoked_at IS NULL
                        AND memory_knowledge_time(r.commit_transaction)<=%s
                        AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id
                          AND (x.area='relation' OR (x.area='scene' AND x.scene_key=%s AND x.branch=%s)))''',
                      (ref['id'], ref['rev'], source_session, known_at, scene, branch)).fetchone()[0]
                    text = text[:prefix or 0]
                    if not text:
                        continue
            if private_contact and (kind == 'inline' or data['stage'] != 'final_input' or
                                    meta['speaker'] != user or meta['origin'] != 'conversation'):
                continue
            spoken_at = datetime.fromisoformat(meta['at'].replace('Z', '+00:00'))
            if filters.get('event_from') and spoken_at < filters['event_from']:
                continue
            if filters.get('event_before') and spoken_at >= filters['event_before']:
                continue
            if private_contact and not matches_description(text, spoken_at, filters):
                continue
            evidence = {'ref': {'authority': 'service', 'id': ref['id'], 'rev': ref['rev']},
                        'speaker': meta['speaker'], 'origin': meta['origin'], 'at': meta['at'],
                        'modality': meta['modality'], 'citation': 'quote', 'excerpt': text,
                        'recorded_at': recorded_at.isoformat()}
            if 'source_zone' in meta:
                evidence['source_zone'] = meta['source_zone']
            hits.append({'evidence': evidence, 'kind': 'scene' if source_scene else 'message', 'text': text, 'area': area})
            if len(hits) >= body.get('limit', 25):
                break
        if candidate_refs is not None:
            candidate_refs.close()
        _check_anchor_expiry(connection, anchor)
        clock = {'as_of': now.isoformat(), 'known_at': known_at.isoformat(), 'zone': zone_name,
                 'local_date': local_date, 'view': ({'mode': 'known', 'known_at': known_at.isoformat()}
                                                    if requested_view['mode'] == 'known' else {'mode': 'live'}), 'previous_contact_at': contact,
                 'precision': 'second'}
        coverage = {'observation': 'unknown_gaps', 'facts': 'partial', 'pending': True}
        if private_contact:
            coverage['same_contact'] = True
            if filters.get('described') or filters.get('visit'):
                coverage['description'] = True
            if current_session:
                coverage['current_session'] = True
            if semantic_only:
                coverage['semantic_only'] = True
            if hybrid:
                coverage['hybrid'] = True
        return {'stamp': stamp, 'hits': hits, 'coverage': coverage, 'clock': clock}
