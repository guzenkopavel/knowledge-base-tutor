"""Last observable contact, reconstructed under current authorization."""


_TURN_UNREADABLE = object()


def _current_turn_start(connection, identity, session_id, turn, purpose, known_at, as_of):
    """Find the earliest readable message of this turn, without exposing it."""
    from services.memory.recall import recall_sources
    row = connection.execute('''SELECT s.service_id,r.source_rev,
            (r.event->'meta'->>'at')::timestamptz AS occurred
          FROM memory_event_sources s
          JOIN LATERAL (SELECT source_rev,event FROM memory_event_revisions r
            WHERE (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
               =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
              AND memory_knowledge_time(r.commit_transaction)<=%s ORDER BY r.source_rev DESC LIMIT 1) r ON true
          WHERE s.session_id=%s AND s.turn_id=%s AND s.source_kind='event'
            AND r.event->'data'->>'kind'='message'
            AND (r.event->'meta'->>'at')::timestamptz<=%s
          ORDER BY occurred,s.service_id LIMIT 1 FOR SHARE OF s''',
          (known_at,session_id,turn,as_of)).fetchone()
    if not row:
        return None
    source,rev,occurred = row
    hits = recall_sources(connection,identity,session_id,{'lookup':{'by_refs':[{'id':source,'rev':rev}]},
        'purpose':purpose,'view':{'mode':'known','known_at':known_at},'limit':1})['hits']
    # If the first message is no longer readable, do not infer a later start
    # from another event or mistake a subsequent contact for a previous one.
    return occurred if hits else _TURN_UNREADABLE


def previous_contact(connection, identity, session_id, session, body, scope, known_at, as_of):
    # Without the runtime's turn identifier we cannot distinguish the current
    # input from an earlier contact and must not claim that it preceded itself.
    turn = body.get('turn_id')
    if not turn:
        return None
    view = body.get('view') or {'mode': 'live'}
    cutoff = min(as_of, known_at)
    inclusive = True
    if view['mode'] == 'at':
        cutoff = min(cutoff, view['valid_at'])
    elif view['mode'] == 'between':
        inclusive = view['before'] > cutoff
        cutoff = min(cutoff, view['before'])
    start = _current_turn_start(connection,identity,session_id,turn,body['purpose'],known_at,as_of)
    if start is _TURN_UNREADABLE:
        return None
    if start is not None and start <= cutoff:
        cutoff, inclusive = start, False
    scene, branch = session[5:7]
    position = None
    while True:
        rows = connection.execute('''SELECT s.service_id,r.source_rev,r.event->'data',
            (r.event->'meta'->>'at')::timestamptz AS occurred
          FROM memory_event_sources s
          JOIN LATERAL (SELECT source_rev,event FROM memory_event_revisions r
            WHERE (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
               =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
              AND memory_knowledge_time(r.commit_transaction)<=%s ORDER BY r.source_rev DESC LIMIT 1) r ON true
          JOIN memory_sessions original ON original.session_id=s.session_id
          JOIN memory_scope_grants g ON
            (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
             =(original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
               original.audience,original.scene_key,original.branch,%s)
          WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s)
            AND s.source_kind='event' AND s.revoked_at IS NULL
            AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
            AND NOT (s.session_id=%s AND s.turn_id=%s)
            AND ((r.event->'meta'->>'at')::timestamptz<%s OR
                 (%s AND (r.event->'meta'->>'at')::timestamptz=%s))
            AND (%s::timestamptz IS NULL OR ((r.event->'meta'->>'at')::timestamptz,s.service_id)<(%s,%s))
            AND NOT EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
              AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s)))
            AND ((r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'
                  AND r.event->'meta'->>'role'='user' AND r.event->'meta'->>'speaker'=%s
                  AND r.event->'meta'->>'origin'='conversation')
              OR (r.event->'data'->>'kind'='delivery' AND (r.event->'data'->>'prefix_chars')::integer>0))
          ORDER BY occurred DESC,s.service_id DESC LIMIT 32 FOR SHARE OF s,g''',
          (known_at,identity.principal)+scope+(scene,branch,session_id,turn,cutoff,inclusive,cutoff,
           position[0] if position else None,position[0] if position else None,
           position[1] if position else '',scene,branch,scope[2])).fetchall()
        if not rows:
            return None
        refs = []
        for source,rev,data,_ in rows:
            ref = data['target'] if data['kind'] == 'delivery' else {'id':source,'rev':rev}
            refs.append({'id':ref['id'],'rev':ref['rev']})
        # Reopen source text through the same current revocation, correction,
        # audience and initiative checks used for actual retrieval. For a
        # delivery this also proves a nonempty authorized displayed prefix.
        from services.memory.recall import recall_sources
        hits = recall_sources(connection,identity,session_id,{'lookup':{'by_refs':refs},
            'purpose':body['purpose'],'view':{'mode':'known','known_at':known_at},'limit':32})['hits']
        allowed = {(h['evidence']['ref']['id'],h['evidence']['ref']['rev']) for h in hits}
        for (_,_,_,occurred),ref in zip(rows,refs):
            if (ref['id'],ref['rev']) in allowed:
                return occurred.isoformat()
        position = (rows[-1][3],rows[-1][0])
