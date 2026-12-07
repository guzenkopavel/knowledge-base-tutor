"""Capture an authorized Hindsight window and recheck it before binding evidence."""
import json

from services.memory.engine_windows import window_current
from services.memory.profile_evidence import _source, _valid_source
from services.memory.profile_extraction import issue_candidates, normalize_candidates
from services.memory.profile_utterance import utterance_words
from services.memory.scope import ContactNotAuthorized


def _reject_repeated_window(sources, proposals, definitions):
    seen = set()
    for source_id, group in proposals.items():
        text = sources[source_id]['text']
        for fact in normalize_candidates(text, group, definitions):
            key = (utterance_words(text), json.dumps(fact, sort_keys=True, ensure_ascii=False, separators=(',', ':')))
            if key in seen:
                raise ValueError('repeated utterance cannot be independent window evidence')
            seen.add(key)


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
        # Source IDs are opaque random values; sorting by them can attach a
        # repeated utterance to the later source and let it survive when the
        # original is forgotten. Use actual committed knowledge order and a
        # deterministic tie-breaker before the duplicate filter selects one.
        members = connection.execute('''SELECT j.source_id,j.source_rev FROM memory_engine_window_members m
          JOIN memory_engine_jobs j ON j.job_id=m.job_id
          JOIN memory_event_sources s ON s.service_id=j.source_id
          JOIN memory_event_revisions e ON
            (e.app_id,e.tenant_id,e.user_id,e.persona_id,e.principal,e.scene_key,e.branch,e.source_id,e.source_rev)=
            (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,j.source_rev)
          WHERE m.window_id=%s
          ORDER BY memory_knowledge_time(e.commit_transaction),s.session_id,s.seq,j.source_id''',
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
        # Revalidate at the publication boundary as well as at the model
        # boundary: a future extractor or a replay must not bypass the rule.
        # The transaction rolls back all proofs if a batch has duplicate text.
        _reject_repeated_window(sources, proposals, definitions)
        app, tenant, user, _ = snapshot['scope']
        return [item for source_id, group in proposals.items()
                for item in issue_candidates(connection, app, tenant, user, source_id,
                                             sources[source_id]['revision'], group, definitions)]
