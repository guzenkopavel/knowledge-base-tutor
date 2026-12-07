"""Durable, independently consumed source intents for the Memory engine."""
from hashlib import sha256
import json
from uuid import uuid4


def _opaque(prefix, parts):
    value = json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()
    return prefix + sha256(value).hexdigest()


def register_outbox(connection, limit=100):
    """Register revisions once without consuming outbox events for other owners."""
    with connection.transaction():
        rows = connection.execute('''SELECT o.outbox_id,o.app_id,o.tenant_id,o.user_id,o.persona_id,
          o.payload->>'source_id',(o.payload->>'rev')::integer,s.scene_key,s.branch
          FROM memory_outbox o JOIN memory_event_sources s ON s.service_id=o.payload->>'source_id'
          WHERE o.kind IN ('source.created','source.revised')
            AND NOT EXISTS (SELECT 1 FROM memory_engine_outbox_seen seen WHERE seen.outbox_id=o.outbox_id)
          ORDER BY o.created_at,o.outbox_id LIMIT %s FOR UPDATE OF o SKIP LOCKED''', (limit,)).fetchall()
        for outbox, app, tenant, user, persona, source, revision, scene, branch in rows:
            bank = _opaque('bank-', [app,tenant,user,persona,scene,branch])
            document = _opaque('doc-', [app,tenant,user,persona,scene,branch,source,revision])
            job = uuid4()
            connection.execute('''INSERT INTO memory_engine_jobs
              (job_id,outbox_id,app_id,tenant_id,user_id,persona_id,source_id,source_rev,bank_id,document_id,operation_id)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (source_id,source_rev) DO NOTHING''',
              (job,outbox,app,tenant,user,persona,source,revision,bank,document,job))
            connection.execute('INSERT INTO memory_engine_outbox_seen(outbox_id) VALUES (%s) ON CONFLICT DO NOTHING',
                               (outbox,))
        return len(rows)


def source_state(connection, job_id, *, with_authority=False):
    """Recheck current scope, source, redaction, supersession and writing policy.

    Returns content only while it remains eligible. Generated and tool events are
    deliberately excluded until delivery and provenance can be represented fully.
    """
    def result(state, text, epoch, authority=None):
        return (state,text,epoch,authority) if with_authority else (state,text,epoch)

    row = connection.execute('''SELECT s.current_rev,s.revoked_at,r.event,s.source_kind,p.write_enabled,p.policy_epoch,
      EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id),
      EXISTS (SELECT 1 FROM memory_record_basis old JOIN memory_records m ON m.record_id=old.record_id
        WHERE old.source_id=s.service_id AND old.source_rev=j.source_rev AND m.revoked_at IS NULL
          AND old.record_rev<m.current_rev AND NOT EXISTS (SELECT 1 FROM memory_record_basis current
            WHERE current.record_id=m.record_id AND current.record_rev=m.current_rev
              AND current.source_id=old.source_id AND current.source_rev=old.source_rev)),
      session.channel,session.audience
      FROM memory_engine_jobs j JOIN memory_event_sources s ON s.service_id=j.source_id
      JOIN memory_sessions session ON session.session_id=s.session_id
      JOIN memory_event_revisions r ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
        =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,j.source_rev)
      JOIN memory_pair_policies p ON (p.app_id,p.tenant_id,p.user_id,p.persona_id)=(j.app_id,j.tenant_id,j.user_id,j.persona_id)
      WHERE j.job_id=%s FOR SHARE OF s,p''', (job_id,)).fetchone()
    if not row:
        return result('retired', None, None)
    current, revoked, event, kind, writing, epoch, redacted, superseded, channel, audience = row
    revision = connection.execute('SELECT source_rev FROM memory_engine_jobs WHERE job_id=%s', (job_id,)).fetchone()[0]
    if revoked or current != revision or redacted or superseded:
        return result('retired', None, epoch)
    if kind == 'inline':
        speaker, role = event['inline']['speaker'], None
    else:
        speaker, role = event['meta']['speaker'], event['meta']['role']
    # Existence alone is insufficient: keep both grants locked until the
    # caller commits the decision to send or publish this source. Revocation
    # must not race between the check and the corresponding local state.
    authority = connection.execute('''SELECT g.grant_generation,sg.grant_generation FROM memory_engine_jobs j
      JOIN memory_event_sources s ON s.service_id=j.source_id
      JOIN memory_scope_grants g ON
        (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)=
        (s.app_id,s.tenant_id,s.user_id,s.persona_id,%s,%s,s.scene_key,s.branch,s.principal)
      JOIN memory_speaker_grants sg ON
        (sg.app_id,sg.tenant_id,sg.user_id,sg.persona_id,sg.channel,sg.audience,sg.scene_key,sg.branch,sg.principal,sg.speaker)=
        (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal,%s)
        AND (%s::text IS NULL OR sg.role=%s)
      WHERE j.job_id=%s ORDER BY sg.role LIMIT 1 FOR SHARE OF g,sg''',
      (channel,audience,speaker,role,role,job_id)).fetchone()
    if not authority:
        return result('retired', None, epoch)
    if not writing:
        return result('paused', None, epoch)
    if kind == 'inline':
        text = event['inline']['text']
    elif event['data']['kind'] == 'message' and event['data']['stage'] == 'final_input':
        text = event['data']['text']
    else:
        return result('unsupported', None, epoch)
    return result('eligible', text, epoch, authority)


def published_authority_current(connection, job_id):
    """Reopen both the source and the authority captured by this retain.

    Must be used inside the caller's transaction. Old jobs without captured
    generations are deliberately untrusted until they have been rebuilt.
    """
    row = connection.execute('''SELECT status,policy_epoch,scope_grant_generation,speaker_grant_generation
      FROM memory_engine_jobs WHERE job_id=%s FOR SHARE''', (job_id,)).fetchone()
    if not row or row[0] != 'published' or row[2] is None or row[3] is None:
        return False
    state, _, epoch, authority = source_state(connection, job_id, with_authority=True)
    return state == 'eligible' and epoch == row[1] and authority == (row[2],row[3])
