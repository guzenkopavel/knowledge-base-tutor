"""Capture declared gateway messages through the normal event authority."""
from hashlib import sha256

from services.memory.events import InvalidEvent, MemoryDisabled, StaleContext, append_event
from services.memory.policies import lock_authorized_session
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import new_id


def _key(request_id, part):
    return 'gw' + sha256((request_id + ':' + str(part)).encode()).hexdigest()


def _envelope(memory, meta, text, stage):
    return {'write_ref': memory.write_ref, 'policy_epoch': memory.policy_epoch, 'branch_rev': memory.branch_rev,
            'event': {'meta': meta.model_dump(mode='json', exclude_none=True),
                      'data': {'kind': 'message', 'stage': stage, 'text': text}}}


def _capture_authorized(connection, identity, session_id, memory, meta):
    """Check write authority and the announced assistant before upstream."""
    lock_current_identity(connection, identity)
    session = lock_authorized_session(connection, identity, session_id)
    tenant, user, persona, branch_rev, _, scene, branch, channel, audience = session
    scope = (identity.app_id, tenant, user, persona)
    policy = connection.execute('''SELECT write_enabled,policy_epoch,write_ref FROM memory_pair_policies
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
    if not policy or not policy[0]:
        raise MemoryDisabled()
    if (memory.policy_epoch, memory.write_ref, memory.branch_rev) != (policy[1], policy[2], branch_rev):
        raise StaleContext()
    if meta is None:
        return
    grant = connection.execute('''SELECT 1 FROM memory_speaker_grants
      WHERE (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker)
      =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''',
      (identity.app_id,tenant,identity.principal,user,persona,channel,audience,scene,branch,meta.role,meta.speaker)).fetchone()
    if not grant:
        raise ContactNotAuthorized()
    paused = connection.execute('''SELECT 1 FROM memory_policy_intervals
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
        AND %s::timestamptz>=paused_from AND (paused_until IS NULL OR %s::timestamptz<paused_until) LIMIT 1''',
        scope + (meta.at, meta.at)).fetchone()
    if paused:
        raise StaleContext()


def capture_inputs(connection, identity, session_id, body, request_id, *, profile_baseline=None):
    """Atomically append only selected inputs; caller may wrap in a larger transaction.

    Persist commit timestamps only after the outer transaction commits. Existing
    event sources deduplicate with direct appendEvent regardless of request key.
    """
    memory = body.memory
    if memory is None or memory.capture == 'off':
        return []
    if 'event.write' not in identity.permissions:
        raise ContactNotAuthorized()
    chosen = body.captured_inputs()
    output = memory.output.meta if body.capture_output() else None
    metas = [item.meta for item, _ in chosen] + ([output] if output else [])
    # Two revisions of one source cannot both remain current after capture;
    # likewise output must not later invalidate a captured input in this turn.
    if (len({meta.source_id for meta in metas}) != len(metas)
            or len({meta.event_id for meta in metas}) != len(metas)):
        raise InvalidEvent()
    with connection.transaction():
        _capture_authorized(connection, identity, session_id, memory, output)
        receipts = []
        for item, message in chosen:
            stage = 'final_input' if message.role == 'user' else 'generated'
            receipt = append_event(connection, identity, session_id,
                _envelope(memory, item.meta, message.content, stage), _key(request_id, item.index),
                profile_baseline=profile_baseline)
            receipts.append(receipt)
        return receipts


def capture_output(connection, identity, session_id, body, request_id, text):
    """Record completed generation, never a delivery confirmation."""
    if not body.capture_output():
        return None
    if 'event.write' not in identity.permissions:
        raise ContactNotAuthorized()
    if not isinstance(text, str) or not 1 <= len(text) <= 16000:
        raise InvalidEvent()
    return append_event(connection, identity, session_id,
                        _envelope(body.memory, body.memory.output.meta, text, 'generated'),
                        _key(request_id, 'output'))


class _RollbackOutputProbe(Exception):
    pass


def preflight_output_revision(connection, identity, session_id, body, request_id, packet_id):
    """Reject a new output revision that would invalidate the packet before streaming.

    The generated text is not known yet. A rolled-back placeholder lets the
    normal append and packet checks prove the structural conditions for the
    next revision without publishing it. Existing-revision retries depend on
    the actual generated text and are intentionally not decided here.
    """
    if not body.capture_output():
        return False
    meta = body.memory.output.meta
    source = connection.execute('''SELECT s.current_rev FROM memory_event_sources s
      JOIN memory_sessions session ON session.session_id=%s
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
        =(session.app_id,session.tenant_id,session.user_id,session.persona_id,%s,
          session.scene_key,session.branch,%s) FOR UPDATE OF s''',
      (session_id,identity.principal,meta.source_id)).fetchone()
    if (source and source[0] != meta.source_rev - 1) or (not source and meta.source_rev != 1):
        # Equality can be a valid idempotent replay, but only the completed
        # generated text can prove that it matches the stored revision.
        return True
    try:
        with connection.transaction():
            receipt = capture_output(connection, identity, session_id, body, request_id, 'preflight')
            if packet_id:
                assert_packet_advance_safe(connection, packet_id, [receipt])
            raise _RollbackOutputProbe()
    except _RollbackOutputProbe:
        pass
    return False


def revalidate_pending_output(connection, identity, session_id, body):
    """Check that another writer has not consumed the pending output revision."""
    if not body.capture_output():
        return
    meta = body.memory.output.meta
    with connection.transaction():
        _capture_authorized(connection, identity, session_id, body.memory, meta)
        # The next revision can still be unoccupied while another writer has
        # consumed its event_id for a different source. The event namespace is
        # per application, tenant and principal, not per session or source.
        occupied = connection.execute('''SELECT 1 FROM memory_event_revisions e
          JOIN memory_sessions session ON session.session_id=%s
          WHERE (e.app_id,e.tenant_id,e.principal,e.event_id)=
                (session.app_id,session.tenant_id,%s,%s) LIMIT 1 FOR SHARE OF e''',
          (session_id,identity.principal,meta.event_id)).fetchone()
        if occupied:
            raise StaleContext()
        source = connection.execute('''SELECT s.current_rev,s.revoked_at,s.session_id,s.source_kind,
          EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
            AND (d.area='relation' OR (d.area='scene' AND d.scene_key=session.scene_key AND d.branch=session.branch)))
          FROM memory_event_sources s JOIN memory_sessions session ON session.session_id=%s
          WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
            =(session.app_id,session.tenant_id,session.user_id,session.persona_id,%s,
              session.scene_key,session.branch,%s) FOR SHARE OF s''',
          (session_id,identity.principal,meta.source_id)).fetchone()
        if source is None:
            if meta.source_rev != 1:
                raise StaleContext()
        elif (source[0] != meta.source_rev - 1 or source[1] is not None or source[2] != session_id
              or source[3] != 'event' or source[4]):
            raise StaleContext()
        # Closing a turn forbids a new revision as well as a new source.
        turn = connection.execute('''SELECT closed FROM memory_turns
          WHERE session_id=%s AND turn_id=%s FOR SHARE''', (session_id,meta.turn_id)).fetchone()
        if turn and turn[0]:
            raise StaleContext()


def revalidate_inputs(connection, identity, session_id, body, receipts):
    """Recheck captured sources and speaker grants before further disclosure."""
    if body.memory is None or body.memory.capture == 'off':
        return
    selected = body.captured_inputs()
    if len(selected) != len(receipts) or 'event.write' not in identity.permissions:
        raise ContactNotAuthorized()
    with connection.transaction():
        output = body.memory.output.meta if body.capture_output() else None
        _capture_authorized(connection, identity, session_id, body.memory, output)
        for (item, _), receipt in zip(selected, receipts):
            _capture_authorized(connection, identity, session_id, body.memory, item.meta)
            source = receipt['source']
            current = connection.execute('''SELECT s.current_rev,s.revoked_at,s.session_id,
              EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                AND (d.area='relation' OR (d.area='scene' AND d.scene_key=session.scene_key AND d.branch=session.branch)))
              FROM memory_event_sources s JOIN memory_sessions session ON session.session_id=%s
              WHERE s.app_id=%s AND s.service_id=%s FOR SHARE OF s''',
              (session_id, identity.app_id, source['id'])).fetchone()
            if not current or current[0] != source['rev'] or current[1] is not None or current[2] != session_id or current[3]:
                raise StaleContext()


def revalidate_output(connection, identity, session_id, body, receipt):
    if receipt is None:
        return
    with connection.transaction():
        _capture_authorized(connection, identity, session_id, body.memory, body.memory.output.meta)
        source = receipt['source']
        current = connection.execute('''SELECT s.current_rev,s.revoked_at,s.session_id,
          EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
            AND (d.area='relation' OR (d.area='scene' AND d.scene_key=session.scene_key AND d.branch=session.branch)))
          FROM memory_event_sources s JOIN memory_sessions session ON session.session_id=%s
          WHERE s.app_id=%s AND s.service_id=%s FOR SHARE OF s''',
          (session_id, identity.app_id, source['id'])).fetchone()
        if not current or current[0] != source['rev'] or current[1] is not None or current[2] != session_id or current[3]:
            raise StaleContext()


def advance_packet(connection, packet_id):
    """Fork a locked packet after this transaction's own event writes.

    Caller must first run _packet under the same outer transaction and retain
    its subject-version lock until this fork has been inserted. Only metadata
    and existing authorized references are copied; no newly captured content
    becomes part of the old packet.
    """
    derived = new_id('pkt')
    inserted = connection.execute('''INSERT INTO memory_context_packets
      (packet_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,config_revision,
       branch_rev,policy_epoch,version,grant_fingerprint,turn_id,purpose,as_of,expires_at,view,known_at,
       checkpoint_id,profile_request,profile_snapshot,profile_version,profile_dictionary,profile_value_hash,source_manifest_complete,identical_input_safe,candidate_manifest_complete,
       vector_query_digest,vector_refs,vector_query_origin)
      SELECT %s,p.app_id,p.tenant_id,p.user_id,p.persona_id,p.principal,p.credential_digest,p.session_id,
       p.config_revision,p.branch_rev,p.policy_epoch,v.version,p.grant_fingerprint,p.turn_id,p.purpose,
       p.as_of,p.expires_at,p.view,p.known_at,p.checkpoint_id,p.profile_request,p.profile_snapshot,
       p.profile_version,p.profile_dictionary,p.profile_value_hash,p.source_manifest_complete,p.identical_input_safe,p.candidate_manifest_complete,
       p.vector_query_digest,p.vector_refs,CASE WHEN p.vector_query_digest IS NOT NULL
           THEN COALESCE(p.vector_query_origin,p.packet_id) ELSE NULL END
      FROM memory_context_packets p JOIN memory_subject_versions v
      ON (v.app_id,v.tenant_id,v.user_id)=(p.app_id,p.tenant_id,p.user_id)
      WHERE p.packet_id=%s AND NOT p.course_evidence AND p.expires_at>clock_timestamp() RETURNING packet_id''',
      (derived,packet_id)).fetchone()
    if not inserted:
        raise StaleContext()
    connection.execute('''INSERT INTO memory_context_packet_blocks
      (packet_id,block_index,record_id,record_rev,area,use_kind,reading)
      SELECT %s,block_index,record_id,record_rev,area,use_kind,reading FROM memory_context_packet_blocks
      WHERE packet_id=%s''', (derived,packet_id))
    connection.execute('''INSERT INTO memory_context_packet_sources(packet_id,source_id)
      SELECT %s,source_id FROM memory_context_packet_sources WHERE packet_id=%s''', (derived,packet_id))
    connection.execute('''INSERT INTO memory_context_packet_candidates(packet_id,source_id)
      SELECT %s,source_id FROM memory_context_packet_candidates WHERE packet_id=%s''', (derived,packet_id))
    connection.execute('''INSERT INTO memory_context_profile_blocks
      (packet_id,block_index,view_id,revision,use_kind)
      SELECT %s,block_index,view_id,revision,use_kind FROM memory_context_profile_blocks
      WHERE packet_id=%s''', (derived,packet_id))
    return derived


def assert_packet_advance_safe(connection, packet_id, receipts):
    """Allow only revisions proven unable to have influenced the old packet.

    Undelivered generated messages are excluded from recall and engine input,
    but their timestamps can affect the computed beginning of a turn, and
    callers can explicitly include their references in already_present. A
    missing manifest, included reference, timestamp change, delivery, derived
    source, record basis/condition, or profile proof makes the proof unavailable. The caller holds the subject-
    version write lock acquired by append_event throughout check and fork.
    """
    for item in receipts:
        if item['applied'] != 'accepted' or item['source']['rev'] <= 1:
            continue
        source = item['source']['id']
        safe = connection.execute('''SELECT 1 FROM memory_event_sources s
          JOIN memory_event_revisions r ON
            (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
            (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,%s)
          JOIN memory_event_revisions previous ON
            (previous.app_id,previous.tenant_id,previous.user_id,previous.persona_id,previous.principal,
             previous.scene_key,previous.branch,previous.source_id,previous.source_rev)=
            (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,r.source_rev-1)
          JOIN memory_context_packets p ON p.packet_id=%s AND p.source_manifest_complete
          WHERE s.service_id=%s AND s.session_id=p.session_id AND s.revoked_at IS NULL
            AND r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='generated'
            AND NOT EXISTS (SELECT 1 FROM memory_context_packet_sources x WHERE x.packet_id=p.packet_id AND x.source_id=s.service_id)
            AND NOT EXISTS (SELECT 1 FROM memory_checkpoints c
                            WHERE c.checkpoint_id=p.checkpoint_id AND s.seq<=c.through_seq)
            AND (r.event->'meta'->>'at')::timestamptz=(previous.event->'meta'->>'at')::timestamptz
            AND ((r.event->'meta')-'source_rev'-'event_id'-'at')=
                ((previous.event->'meta')-'source_rev'-'event_id'-'at')
            AND NOT EXISTS (SELECT 1 FROM memory_source_dependencies d WHERE d.basis_id=s.service_id)
            AND NOT EXISTS (SELECT 1 FROM memory_record_basis b WHERE b.source_id=s.service_id)
            AND NOT EXISTS (SELECT 1 FROM memory_record_conditions c WHERE c.source_id=s.service_id)
            AND NOT EXISTS (SELECT 1 FROM memory_profile_proofs p WHERE p.source_id=s.service_id)''',
            (item['source']['rev'],packet_id,source)).fetchone()
        if not safe:
            # A final user message may be revised if its data is identical,
            # or only its text changed and it was outside the complete tail
            # candidate set. Metadata must remain identical in both cases.
            safe = connection.execute('''SELECT 1 FROM memory_event_sources s
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,%s)
              JOIN memory_event_revisions previous ON
                (previous.app_id,previous.tenant_id,previous.user_id,previous.persona_id,previous.principal,
                 previous.scene_key,previous.branch,previous.source_id,previous.source_rev)=
                (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,r.source_rev-1)
              JOIN memory_context_packets p ON p.packet_id=%s AND p.source_manifest_complete AND p.identical_input_safe
              WHERE s.service_id=%s AND s.session_id=p.session_id AND s.revoked_at IS NULL
                AND r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'
                AND (r.event->'data'=previous.event->'data' OR
                  (p.candidate_manifest_complete
                   AND (r.event->'data')-'text'=(previous.event->'data')-'text'
                   AND NOT EXISTS (SELECT 1 FROM memory_context_packet_candidates c
                                   WHERE c.packet_id=p.packet_id AND c.source_id=s.service_id)))
                AND ((r.event->'meta')-'source_rev'-'event_id')=((previous.event->'meta')-'source_rev'-'event_id')
                AND NOT EXISTS (SELECT 1 FROM memory_context_packet_sources x WHERE x.packet_id=p.packet_id AND x.source_id=s.service_id)
                AND NOT EXISTS (SELECT 1 FROM memory_checkpoints c
                                WHERE c.checkpoint_id=p.checkpoint_id AND s.seq<=c.through_seq)
                AND NOT EXISTS (SELECT 1 FROM memory_source_dependencies d WHERE d.basis_id=s.service_id)
                AND NOT EXISTS (SELECT 1 FROM memory_record_basis b WHERE b.source_id=s.service_id)
                AND NOT EXISTS (SELECT 1 FROM memory_record_conditions c WHERE c.source_id=s.service_id)
                AND NOT EXISTS (SELECT 1 FROM memory_profile_proofs q WHERE q.source_id=s.service_id)''',
                (item['source']['rev'],packet_id,source)).fetchone()
        if not safe:
            raise StaleContext()
