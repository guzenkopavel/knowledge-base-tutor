"""Versioned pgvector candidates; all text and permissions remain authoritative elsewhere."""
import json
import math
from uuid import uuid4

from services.memory.engine_queue import source_state
from services.memory.events import MemoryDisabled
from services.memory.policies import lock_authorized_session
from services.memory.scope import lock_current_identity


def _vector(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 3072:
        raise ValueError('invalid embedding dimensions')
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in values):
        raise ValueError('invalid embedding')
    if not any(x != 0 for x in values):
        raise ValueError('zero embedding')
    return json.dumps(values, allow_nan=False, separators=(',', ':'))


def publish_vector(connection, job_id, model_revision, values, expected_policy_epoch, *, expected_authority=None):
    """Publish an asynchronously generated vector only for the still-current input."""
    encoded = _vector(values)
    if not isinstance(model_revision, str) or not 1 <= len(model_revision) <= 200:
        raise ValueError('invalid model revision')
    with connection.transaction():
        state, _, epoch, authority = source_state(connection, job_id, with_authority=True)
        if (state != 'eligible' or epoch != expected_policy_epoch
                or expected_authority is not None and authority != expected_authority):
            return False
        connection.execute('''INSERT INTO memory_source_embeddings(job_id,model_revision,dimensions,embedding)
          VALUES (%s,%s,%s,%s::vector) ON CONFLICT(job_id,model_revision,dimensions) DO UPDATE
          SET dimensions=EXCLUDED.dimensions,embedding=EXCLUDED.embedding,created_at=clock_timestamp()''',
          (job_id,model_revision,len(values),encoded))
        return True


def search_vectors(connection, identity, session_id, model_revision, values, limit=32, purpose='direct_answer', min_similarity=0.3, filters=None, anchor_body=None):
    """Return only authorized references, ranked in one exact model space."""
    encoded = _vector(values)
    if (not isinstance(model_revision, str) or not 1 <= len(model_revision) <= 200
            or not 1 <= limit <= 128 or purpose not in ('direct_answer','initiative')
            or isinstance(min_similarity,bool) or not isinstance(min_similarity,(int,float))
            or not math.isfinite(min_similarity) or not -1 <= min_similarity <= 1):
        raise ValueError('invalid vector search')
    with connection.transaction():
        same_contact = bool(filters and filters.get('same_contact'))
        if same_contact:
            connection.execute("SET LOCAL statement_timeout = '250ms'")
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        scope = (identity.app_id,) + tuple(session[:3])
        policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        # Writers advance this barrier in the same transaction as revocation or
        # revision. Hold it through every candidate page and provenance check.
        version=connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''',scope[:3]).fetchone()[0]
        anchor = None
        if anchor_body and anchor_body.get('anchor_packet_id'):
            from services.memory.packets import checked_anchor, grant_fingerprint
            stamp={'version':version,'policy_epoch':policy[1],'branch_rev':session[3]}
            now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
            anchor=checked_anchor(connection,identity,session_id,anchor_body,scope,stamp,
                                  grant_fingerprint(connection,identity,scope),now)
        from services.memory.recall import recall_sources
        authorized = []
        gap = (identity.config.get('embeddings') or {}).get('max_similarity_gap') if same_contact else None
        if gap is not None and (type(gap) not in (int, float) or not 0 <= gap <= 1):
            return []
        cutoff = None
        # A single PostgreSQL cursor retains its statement snapshot if new
        # embeddings arrive while provenance checks page through candidates.
        with connection.cursor(name='vector_' + uuid4().hex) as cursor:
            cursor.execute('''SELECT j.source_id,j.source_rev,e.embedding <=> %s::vector AS distance FROM memory_source_embeddings e
          JOIN memory_engine_jobs j ON j.job_id=e.job_id
          JOIN memory_event_sources s ON s.service_id=j.source_id
          JOIN memory_sessions original ON original.session_id=s.session_id
          JOIN memory_scope_grants g ON
            (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
            =(original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
              original.audience,original.scene_key,original.branch,%s)
          WHERE (j.app_id,j.tenant_id,j.user_id,j.persona_id)=(%s,%s,%s,%s)
            AND (NOT %s OR (original.channel,original.audience,original.scene_key,original.branch)=(%s,%s,%s,%s))
            AND e.model_revision=%s AND e.dimensions=%s AND s.revoked_at IS NULL AND s.current_rev=j.source_rev
            AND (%s::timestamptz IS NULL OR (e.created_at<=%s::timestamptz
                 AND pg_xact_commit_timestamp(e.xmin)<=%s::timestamptz))
            AND e.embedding <=> %s::vector <= %s
            AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
            AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id
              AND (x.area='relation' OR (x.area='scene' AND x.scene_key=%s AND x.branch=%s)))
          ORDER BY distance,j.source_id FOR SHARE OF s,g''',
          (encoded,identity.principal,)+scope+(same_contact,session[7],session[8],session[5],session[6],
            model_revision,len(values),anchor[0] if anchor else None,
            anchor[0] if anchor else None,anchor[0] if anchor else None,encoded,1-min_similarity,
            session[5],session[6],session[5],session[6]))
            while len(authorized) < limit:
                rows = cursor.fetchmany(32)
                if not rows:
                    break
                distances = {(source, rev): distance for source, rev, distance in rows
                             if cutoff is None or distance <= cutoff}
                if not distances:
                    break
                refs = [{'id':source,'rev':rev} for source,rev in distances]
                read={'lookup':{'by_refs':refs},'purpose':purpose,'filters':filters or {},'limit':32}
                if anchor:
                    read.update({key: anchor_body[key] for key in ('anchor_packet_id','turn_id','view') if key in anchor_body})
                hits = recall_sources(connection,identity,session_id,read)['hits']
                # Only a still-readable source can set the distance of the best match.
                for hit in hits:
                    ref = hit['evidence']['ref']
                    distance = distances[ref['id'], ref['rev']]
                    if gap is not None and cutoff is None:
                        cutoff = distance + gap
                    if cutoff is None or distance <= cutoff:
                        authorized.append({'id': ref['id'], 'rev': ref['rev']})
        return authorized[:limit]
