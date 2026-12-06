"""Fetch untrusted snapshot summaries, then reauthorize every dependency locally."""
import json
import os

from services.memory.engine_windows import window_current
from services.memory.events import MemoryDisabled
from services.memory.hindsight import Hindsight
from services.memory.policies import lock_authorized_session
from services.memory.recall import recall_sources
from services.memory.scope import lock_current_identity


def fetch_summaries(connection, identity, session_id, body):
    """Retrieve candidates without holding database locks over network I/O."""
    settings = identity.config.get('consolidation')
    if (not isinstance(settings,dict) or settings.get('enabled') is not True
            or body.get('purpose') != 'direct_answer' or not body.get('query')
            or (body.get('view') or {'mode':'live'})['mode'] != 'live'
            or body.get('anchor_packet_id')):
        return []
    url = os.getenv('HINDSIGHT_API_URL')
    if not url:
        return []
    with connection.transaction():
        lock_current_identity(connection,identity)
        session = lock_authorized_session(connection,identity,session_id)
        scope = (identity.app_id,)+tuple(session[:3])
        policy = connection.execute('''SELECT read_enabled FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        rows = connection.execute('''SELECT w.window_id,r.snapshot_bank FROM memory_engine_windows w
          JOIN memory_engine_window_runs r USING(window_id)
          WHERE (w.app_id,w.tenant_id,w.user_id,w.persona_id)=(%s,%s,%s,%s)
            AND r.status='summarized' AND EXISTS (SELECT 1 FROM memory_engine_window_members m
              JOIN memory_engine_jobs j ON j.job_id=m.job_id
              JOIN memory_event_sources s ON s.service_id=j.source_id
              WHERE m.window_id=w.window_id AND (s.scene_key='' OR (s.scene_key=%s AND s.branch=%s)))
          ORDER BY r.updated_at DESC,w.window_id LIMIT 4''',scope+tuple(session[5:7])).fetchall()
    engine = Hindsight(url,timeout=(3,20))
    candidates = []
    for window,bank in rows:
        try:
            candidates.append((window,bank,engine.summary(bank)))
        except Exception:
            # A stale or unavailable optional summary must never prevent the
            # authoritative records and PostgreSQL fallback from being used.
            continue
    return candidates


def resolve_summaries(connection, identity, session_id, body, scope, version, candidates, relevant):
    """Must run inside the final context transaction with its scope locks held."""
    if body['purpose'] != 'direct_answer':
        return []
    present = {(ref['id'],ref['rev']) for ref in body.get('already_present',[])}
    blocks = []
    for window,bank,content in candidates[:4]:
        if not isinstance(content,str) or not 1 <= len(content) <= 12000:
            continue
        row = connection.execute('''SELECT 1 FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
          WHERE w.window_id=%s AND r.snapshot_bank=%s AND r.status='summarized'
            AND (w.app_id,w.tenant_id,w.user_id,w.persona_id)=(%s,%s,%s,%s)
          FOR SHARE OF w,r''',(window,bank)+scope).fetchone()
        if not row or not window_current(connection,window):
            continue
        refs = connection.execute('''SELECT j.source_id,m.source_rev FROM memory_engine_window_members m
          JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s ORDER BY j.job_id''',
          (window,)).fetchall()
        if (not 1 <= len(refs) <= 32 or not any(ref in relevant for ref in refs)
                or all(ref in present for ref in refs)):
            continue
        requested = [{'id':source,'rev':rev} for source,rev in refs]
        hits = recall_sources(connection,identity,session_id,{'lookup':{'by_refs':requested},
            'purpose':body['purpose'],'limit':32,'min_version':version})['hits']
        by_ref = {(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev']):hit for hit in hits}
        if any(ref not in by_ref for ref in refs):
            continue
        authorized = [by_ref[ref] for ref in refs]
        evidence = [hit['evidence'] for hit in authorized]
        text = json.dumps({'summary':content,'source_times':[item['at'] for item in evidence]},
                          ensure_ascii=False,separators=(',',':'))
        if len(text) > 16000:
            continue
        blocks.append({'kind':'summary','text':text,'evidence':evidence,
            'area':'scene' if any(hit['area']=='scene' for hit in authorized) else 'relation','use':'on_request'})
    return blocks
