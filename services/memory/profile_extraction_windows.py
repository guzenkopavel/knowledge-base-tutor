"""Capture an authorized Hindsight window and recheck it before binding evidence."""
from services.memory.engine_windows import window_current
from services.memory.profile_evidence import _source, _valid_source
from services.memory.profile_extraction import issue_candidates
from services.memory.scope import ContactNotAuthorized


def capture(connection, window_id):
    """Pin source texts and scope inside a transaction; never call a model here."""
    with connection.transaction():
        row = connection.execute('''SELECT w.app_id,w.tenant_id,w.user_id,w.persona_id,
          a.config_revision,a.config,r.snapshot_bank,r.status
          FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
          JOIN applications a ON a.app_id=w.app_id WHERE w.window_id=%s
          AND NOT EXISTS (SELECT 1 FROM memory_profile_recovery_exclusions e WHERE e.window_id=w.window_id)
          FOR SHARE OF a,w,r''',
          (window_id,)).fetchone()
        if not row:
            raise ContactNotAuthorized()
        app, tenant, user, persona, config_revision, config, bank, status = row
        settings, extraction = config.get('profile_evidence'), config.get('profile_extraction')
        if (config.get('profile_integration') is not True or not isinstance(settings, dict)
                or settings.get('enabled') is not True or not isinstance(extraction, dict)
                or extraction.get('enabled') is not True or status != 'summarized'):
            raise ContactNotAuthorized()
        extractor = extraction.get('extractor', 'hindsight')
        if extractor not in ('hindsight', 'memobase'):
            raise ContactNotAuthorized()
        connection.execute('''SELECT version FROM memory_subject_versions WHERE
          (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', (app, tenant, user)).fetchone()
        if not window_current(connection, window_id):
            raise ContactNotAuthorized()
        members = connection.execute('''SELECT j.source_id,j.source_rev FROM memory_engine_window_members m
          JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s ORDER BY j.source_id''',
          (window_id,)).fetchall()
        sources = []
        for source_id, revision in members:
            source = _source(connection, app, tenant, user, source_id, revision)
            if (not _valid_source(source, user, revision) or not source[5]
                    or source[11] != ''  # Role-play scenes are pair memory, not a user assertion.
                    or source[10] == 'group' and settings.get('allow_group_source') is not True):
                continue
            event = source[2]
            text = event['inline']['text'] if 'inline' in event else event['data']['text']
            at = event['inline']['at'] if 'inline' in event else event['meta']['at']
            sources.append({'id': source_id, 'revision': revision, 'text': text, 'at': at})
        return {'window': window_id, 'scope': (app, tenant, user, persona), 'config_revision': config_revision,
                'bank': bank, 'extractor': extractor, 'sources': sources}


def issue_window(connection, snapshot, proposals, definitions):
    """Bind all proposals atomically only if the complete captured window is current.

    This function must be called in the same outer transaction that records a
    durable owner intent; otherwise the returned proofs must not be submitted.
    The caller supplies a recently authenticated owner dictionary and must also
    rely on the owner to revalidate its current dictionary on claim admission.
    """
    from psycopg.pq import TransactionStatus
    if connection.info.transaction_status == TransactionStatus.IDLE:
        raise ValueError('owner intent requires an outer transaction')
    with connection.transaction():
        if capture(connection, snapshot['window']) != snapshot:
            raise ContactNotAuthorized()
        sources = {source['id']: source for source in snapshot['sources']}
        if not isinstance(proposals, dict) or any(source not in sources for source in proposals):
            raise ValueError('proposal references an uncaptured source')
        app, tenant, user, _ = snapshot['scope']
        return [item for source_id, group in proposals.items()
                for item in issue_candidates(connection, app, tenant, user, source_id,
                                             sources[source_id]['revision'], group, definitions)]
