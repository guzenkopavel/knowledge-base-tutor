"""Metadata-only context anchors, checked under the same locks as reads."""
import hashlib
import json

from services.memory.events import StaleContext


def grant_fingerprint(connection, identity, scope):
    # The relation row is the serialization point for grants that may not yet
    # exist. The scope-grant trigger acquires the matching exclusive lock.
    connection.execute('''SELECT 1 FROM memory_relationships
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
    rows = connection.execute('''SELECT channel,audience,scene_key,branch,grant_generation::text
      FROM memory_scope_grants WHERE (app_id,tenant_id,user_id,persona_id,principal)=(%s,%s,%s,%s,%s)
      ORDER BY channel,audience,scene_key,branch FOR SHARE''', scope + (identity.principal,)).fetchall()
    return hashlib.sha256(json.dumps(rows, separators=(',', ':')).encode()).digest()


def course_grant_fingerprint(connection, identity, scope, session_id, base):
    # Course packets may outlive the speaker grant that authorized their
    # evidence. Bind the exact session scope, including each grant generation.
    session = connection.execute('''SELECT scene_key,branch,channel,audience FROM memory_sessions
      WHERE session_id=%s AND (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
      FOR SHARE''', (session_id, *scope)).fetchone()
    if not session:
        raise StaleContext()
    scene, branch, channel, audience = session
    grants = connection.execute('''SELECT role,speaker,grant_generation::text
      FROM memory_speaker_grants
      WHERE (app_id,tenant_id,user_id,persona_id,principal,channel,audience,scene_key,branch)
      =(%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ORDER BY role,speaker FOR SHARE''',
      scope + (identity.principal, channel, audience, scene, branch)).fetchall()
    encoded = json.dumps([scope, identity.principal, session, grants], separators=(',', ':')).encode()
    return hashlib.sha256(b'persea/course-speaker-grants/v1\0' + base + encoded).digest()


def normalized_view(view):
    return json.loads(json.dumps(view or {'mode': 'live'}, default=lambda value: value.isoformat()))


def vector_query_digest(packet_id, query):
    return hashlib.sha256((packet_id+'\0'+query).encode('utf-8')).digest()


def anchored_vector_refs(connection, packet_id, query):
    if not query:
        return None
    row=connection.execute('SELECT vector_query_digest,vector_refs,vector_query_origin FROM memory_context_packets WHERE packet_id=%s',
                           (packet_id,)).fetchone()
    if not row or row[0] is None or bytes(row[0])!=vector_query_digest(row[2] or packet_id,query):
        return None
    return row[1]


def checked_anchor(connection, identity, session_id, body, scope, stamp, fingerprint, now, check_checkpoint=False):
    if not body.get('anchor_packet_id'):
        return None
    row = connection.execute('''SELECT app_id,tenant_id,user_id,persona_id,principal,credential_digest,
      session_id,config_revision,branch_rev,policy_epoch,version,grant_fingerprint,turn_id,purpose,as_of,expires_at,view,known_at,checkpoint_id,course_evidence
      FROM memory_context_packets WHERE packet_id=%s FOR SHARE''', (body['anchor_packet_id'],)).fetchone()
    if row and row[19]:
        fingerprint = course_grant_fingerprint(connection, identity, scope, session_id, fingerprint)
    expected = scope + (identity.principal, identity.credential_digest, session_id, identity.config_revision,
                        stamp['branch_rev'], stamp['policy_epoch'], stamp['version'], fingerprint,
                        body.get('turn_id'), body['purpose'])
    view = normalized_view(body.get('view'))
    if (not row or tuple(row[:14]) != expected or not body.get('turn_id') or now >= row[15]
            or view != row[16] or (body.get('filters') or {}).get('known_at')
            or (check_checkpoint and body.get('checkpoint_id') != row[18])):
        raise StaleContext()
    return row[14], row[15], row[17]


def store_packet(connection, identity, session_id, body, scope, stamp, fingerprint, packet_id, as_of, expires, blocks,
                 known_at=None, historical_indices=(), vector_refs=(), profile=None, candidate_sources=None):
    connection.execute('''INSERT INTO memory_context_packets
      (packet_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,config_revision,
       branch_rev,policy_epoch,version,grant_fingerprint,turn_id,purpose,as_of,expires_at,view,known_at,checkpoint_id)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)''',
      (packet_id,) + scope + (identity.principal, identity.credential_digest, session_id, identity.config_revision,
       stamp['branch_rev'], stamp['policy_epoch'], stamp['version'], fingerprint, body.get('turn_id'),
       body['purpose'], as_of, expires, json.dumps(normalized_view(body.get('view'))), known_at or as_of,
       body.get('checkpoint_id')))
    # An empty result is still a snapshot. Without its digest, continuation
    # would issue a new vector search and could silently add newer candidates.
    if body.get('query'):
        connection.execute('''UPDATE memory_context_packets SET vector_query_digest=%s,vector_refs=%s::jsonb
          WHERE packet_id=%s''', (vector_query_digest(packet_id,body['query']),json.dumps(list(vector_refs[:64])),packet_id))
    if profile is not None:
        connection.execute('''UPDATE memory_context_packets SET profile_request=%s::jsonb,profile_snapshot=%s,
          profile_version=%s,profile_dictionary=%s,profile_value_hash=%s WHERE packet_id=%s''',
          (json.dumps(profile.request),profile.snapshot,profile.version,profile.dictionary,profile.value_hash,packet_id))
    # Include selected evidence and references the caller already possesses.
    # Profile view IDs have a separately revalidated manifest.
    sources = {ref['id'] for ref in (body.get('already_present') or [])}
    for block in blocks:
        if block.get('area') != 'profile':
            sources.update(evidence['ref']['id'] for evidence in block.get('evidence', []))
    if sources:
        connection.execute('''INSERT INTO memory_context_packet_sources(packet_id,source_id)
          SELECT %s,source_id FROM unnest(%s::text[]) AS source_id''', (packet_id,sorted(sources)))
    # Search and historical selection can change on a new revision even when
    # its text is identical (e.g. revision-specific vector index membership).
    stable = not body.get('query') and normalized_view(body.get('view'))['mode'] == 'live'
    connection.execute('''UPDATE memory_context_packets
      SET source_manifest_complete=true,identical_input_safe=%s WHERE packet_id=%s''',
                       (stable,packet_id))
    if candidate_sources is not None:
        if candidate_sources:
            connection.execute('''INSERT INTO memory_context_packet_candidates(packet_id,source_id)
              SELECT %s,source_id FROM unnest(%s::text[]) AS source_id''',
              (packet_id, sorted(set(candidate_sources))))
        connection.execute('UPDATE memory_context_packets SET candidate_manifest_complete=true WHERE packet_id=%s',
                           (packet_id,))
    for index, block in enumerate(blocks):
        if block.get('area') == 'profile':
            ref = block['evidence'][0]['ref']
            connection.execute('''INSERT INTO memory_context_profile_blocks
              (packet_id,block_index,view_id,revision,use_kind) VALUES (%s,%s,%s,%s,%s)''',
              (packet_id,index,ref['id'],ref['rev'],block['use']))
        if 'record_id' in block:
            connection.execute('''INSERT INTO memory_context_packet_blocks
              (packet_id,block_index,record_id,record_rev,area,use_kind,reading) VALUES (%s,%s,%s,%s,%s,%s,%s)''',
              (packet_id,index,block['record_id'],block['record_rev'],block['area'],block['use'],
               'historical' if index in historical_indices else 'live'))
