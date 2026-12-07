"""Untrusted semantic candidates; the caller must re-open local provenance."""
import os
import re

from services.memory.events import MemoryDisabled
from services.memory.hindsight import Hindsight
from services.memory.policies import lock_authorized_session
from services.memory.scope import lock_current_identity

DOCUMENT = re.compile(r'^doc-[a-f0-9]{64}$')


def search_hindsight(connection, identity, session_id, body):
    view = body.get('view') or {'mode':'live'}
    query = (body.get('lookup') or {}).get('query') or body.get('query')
    if (identity.config.get('semantic_search') is not True or not query or view['mode'] != 'live'
            or (body.get('filters') or {}).get('known_at')):
        return []
    url = os.getenv('HINDSIGHT_API_URL')
    if not url:
        return []
    # No database transaction or row lock spans an external HTTP request.
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        scope = (identity.app_id,) + tuple(session[:3])
        policy = connection.execute('''SELECT read_enabled FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        banks = connection.execute('''SELECT DISTINCT j.bank_id FROM memory_engine_jobs j
          JOIN memory_event_sources s ON s.service_id=j.source_id
          WHERE (j.app_id,j.tenant_id,j.user_id,j.persona_id)=(%s,%s,%s,%s)
            AND j.status='published' AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s))
          ORDER BY j.bank_id LIMIT 2''',scope+tuple(session[5:7])).fetchall()
    result = []
    engine = Hindsight(url,timeout=(3,20))
    for (bank,) in banks:
        try:
            for document in engine.recall_document_ids(bank,query):
                if DOCUMENT.fullmatch(document):
                    result.append((bank,document))
                    if len(result) >= 64:
                        return result
        except Exception:
            # PostgreSQL remains the partial fallback; no engine body is logged.
            continue
    return result
