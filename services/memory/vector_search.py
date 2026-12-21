"""Optional text-to-vector lookup; the external result is never authoritative."""
import os
import math

from services.memory.embedding_worker import _config
from services.memory.embeddings import Embeddings
from services.memory.events import MemoryDisabled
from services.memory.policies import lock_authorized_session
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.vector_store import search_vectors


def semantic_references(connection, identity, session_id, body):
    config=_config(identity.config)
    query=(body.get('lookup') or {}).get('query') or body.get('query')
    view=body.get('view') or {'mode':'live'}
    if (not config or not query or view['mode']!='live'
            or (body.get('filters') or {}).get('known_at')):
        return []
    threshold = identity.config['embeddings'].get('min_similarity', 0.3)
    dated = bool((body.get('filters') or {}).get('described'))
    if dated:
        # The query is normally just a noun phrase. Give the embedding model
        # context for an event search without adding calendar tokens to its score.
        settings = identity.config['embeddings']
        prefix = settings.get('dated_query_prefix', '')
        if not isinstance(prefix, str) or len(prefix) > 80:
            return []
        query = prefix + query
        threshold = settings.get('dated_min_similarity', threshold)
    if (isinstance(threshold, bool) or not isinstance(threshold, (int, float))
            or not math.isfinite(threshold) or not 0 <= threshold <= 1):
        # Invalid configuration cannot silently broaden the result set.
        return []
    endpoint,key=os.getenv('MEMORY_EMBEDDINGS_URL'),os.getenv('MEMORY_EMBEDDINGS_KEY')
    if not endpoint or not key:
        return []
    private_contact = (body.get('filters') or {}).get('same_contact') is True
    with connection.transaction():
        lock_current_identity(connection,identity)
        session=lock_authorized_session(connection,identity,session_id)
        if private_contact and (session[5] or session[8] != 'private'):
            raise ContactNotAuthorized()
        scope=(identity.app_id,)+tuple(session[:3])
        policy=connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        version=connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''',scope[:3]).fetchone()[0]
        if body.get('min_version',0)>version:
            raise MinimumVersionUnavailable()
        if body.get('anchor_packet_id'):
            from services.memory.packets import anchored_vector_refs, checked_anchor, grant_fingerprint
            stamp={'version':version,'policy_epoch':policy[1],'branch_rev':session[3]}
            fingerprint=grant_fingerprint(connection,identity,scope)
            now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
            checked_anchor(connection,identity,session_id,body,scope,stamp,fingerprint,now)
            if anchored_vector_refs(connection,body['anchor_packet_id'],query) is not None:
                return []
    model,dimensions=config
    try:
        vector=Embeddings(endpoint,key,timeout=0.4 if private_contact else 30).embed(query,model,dimensions)
    except Exception:
        # Exact and lexical retrieval remain available and report partial coverage.
        return []
    return search_vectors(connection,identity,session_id,model,vector,limit=64,purpose=body['purpose'],
                          min_similarity=threshold, filters=body.get('filters'), anchor_body=body)
