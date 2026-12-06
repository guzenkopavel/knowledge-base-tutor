"""Durably extract profile candidates and delegate them to their owner."""
import json
import os
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.memory.profile_dictionary_client import fetch as dictionary
from services.memory.profile_extraction import extract_candidates
from services.memory.profile_extraction_windows import capture, issue_window
from services.memory.profile_mutation_client import (MutationConflict, MutationRejected, fence_extraction, recovery_version,
                                                      source_admission_version, submit, version)
from services.memory.scope import ContactNotAuthorized
from services.memory.sessions import new_id


def schedule(connection):
    """Discover completed windows independently of the engine outbox."""
    with connection.transaction():
        # Recovery gets its pre-revocation CAS baseline, never a fresh owner
        # version. Atomically admit the job and remove the temporary fence.
        recovered=connection.execute('''SELECT b.window_id,b.owner_version,b.dictionary_revision,
          b.config_revision,r.snapshot_bank FROM memory_profile_recovery_baselines b
          JOIN memory_engine_window_runs r USING(window_id)
          JOIN memory_engine_windows w USING(window_id) JOIN applications a ON a.app_id=w.app_id
          JOIN memory_profile_recovery_exclusions e USING(window_id)
          WHERE r.status='summarized' AND a.config->'profile_extraction'->'enabled'='true'::jsonb
            AND a.config->'profile_integration'='true'::jsonb
            AND a.config->'profile_evidence'->'enabled'='true'::jsonb
            AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_jobs x WHERE x.window_id=b.window_id)
          ORDER BY b.created_at FOR UPDATE OF b,e,a,r SKIP LOCKED LIMIT 1''').fetchone()
        if recovered:
            window,owner_version,dictionary_revision,config_revision,bank=recovered
            inserted=connection.execute('''INSERT INTO memory_profile_extraction_jobs
              (window_id,owner_version,dictionary_revision,config_revision,snapshot_bank)
              VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING window_id''',
              (window,owner_version,dictionary_revision,config_revision,bank)).fetchone()
            if inserted:
                connection.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
                return True
        return bool(connection.execute('''INSERT INTO memory_profile_extraction_jobs(window_id)
          SELECT r.window_id FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id)
          JOIN applications a ON a.app_id=w.app_id
          WHERE r.status='summarized' AND a.config->'profile_extraction'->'enabled'='true'::jsonb
            AND a.config->'profile_integration'='true'::jsonb
            AND a.config->'profile_evidence'->'enabled'='true'::jsonb
            AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_jobs x WHERE x.window_id=r.window_id)
            AND NOT EXISTS (SELECT 1 FROM memory_profile_recovery_exclusions e WHERE e.window_id=r.window_id)
          ORDER BY r.created_at LIMIT 1 FOR SHARE OF r,a SKIP LOCKED
          ON CONFLICT DO NOTHING RETURNING window_id''').fetchone())


def _claim(connection):
    with connection.transaction():
        row = connection.execute('''SELECT j.window_id,j.status,w.app_id,a.config
          FROM memory_profile_extraction_jobs j JOIN memory_engine_windows w USING(window_id)
          JOIN applications a ON a.app_id=w.app_id
          WHERE j.status IN ('ready','extracting','delivering') AND j.next_attempt<=clock_timestamp()
            AND a.config->'profile_integration'='true'::jsonb
            AND a.config->'profile_evidence'->'enabled'='true'::jsonb
            AND a.config->'profile_extraction'->'enabled'='true'::jsonb
            AND (j.lease_until IS NULL OR j.lease_until<clock_timestamp())
            -- Owner versions belong to the user, not the persona. Keep one
            -- active extraction through delivery per owner; otherwise two
            -- windows can pin the same version and permanently conflict.
            -- The application row locked below serializes this admission
            -- decision across workers. Existing active jobs are drained in
            -- stable order; ready jobs never overtake any active job.
            AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_jobs other
              JOIN memory_engine_windows other_window ON other_window.window_id=other.window_id
              WHERE (other_window.app_id,other_window.tenant_id,other_window.user_id)=
                    (w.app_id,w.tenant_id,w.user_id)
                AND other.window_id<>j.window_id AND other.status IN ('extracting','delivering')
                AND (j.status='ready' OR (other.created_at,other.window_id)<(j.created_at,j.window_id)))
            AND (j.status<>'ready' OR
              (CASE WHEN NOT (a.config ? 'max_jobs') THEN 1
                    WHEN jsonb_typeof(a.config->'max_jobs')='number'
                      AND (a.config->>'max_jobs') ~ '^[0-9]{1,3}$' THEN (a.config->>'max_jobs')::integer
                    ELSE 0 END) >
              ((SELECT count(*) FROM memory_engine_jobs e WHERE e.app_id=a.app_id AND e.status IN ('submitting','polling','retiring'))+
               (SELECT count(*) FROM memory_engine_window_runs r JOIN memory_engine_windows x USING(window_id)
                WHERE x.app_id=a.app_id AND r.status IN ('submitting','polling','consolidation_submitting',
                  'consolidation_polling','summary_submitting','summary_polling','retiring'))+
               (SELECT count(*) FROM memory_profile_extraction_jobs p JOIN memory_engine_windows x USING(window_id)
                WHERE x.app_id=a.app_id AND p.status='extracting')))
          ORDER BY j.next_attempt,j.created_at FOR UPDATE OF j,a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return None
        window, status, app, config = row
        # Recheck in a new READ COMMITTED statement after locking the app row.
        # The candidate query's snapshot can precede another worker's commit
        # even when its row lock is acquired only after that commit.
        competing = connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs j
          JOIN memory_engine_windows w ON w.window_id=j.window_id
          JOIN memory_engine_windows other_window ON
            (other_window.app_id,other_window.tenant_id,other_window.user_id)=(w.app_id,w.tenant_id,w.user_id)
          JOIN memory_profile_extraction_jobs other ON other.window_id=other_window.window_id
          WHERE j.window_id=%s AND other.window_id<>j.window_id
            AND other.status IN ('extracting','delivering')
            AND (j.status='ready' OR (other.created_at,other.window_id)<(j.created_at,j.window_id))
          LIMIT 1''', (window,)).fetchone()
        if competing:
            return None
        if status == 'ready':
            maximum = config.get('max_jobs', 1)
            active = connection.execute('''SELECT
              (SELECT count(*) FROM memory_engine_jobs WHERE app_id=%s AND status IN ('submitting','polling','retiring'))+
              (SELECT count(*) FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=%s AND r.status IN ('submitting','polling','consolidation_submitting',
                  'consolidation_polling','summary_submitting','summary_polling','retiring'))+
              (SELECT count(*) FROM memory_profile_extraction_jobs j JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=%s AND j.status='extracting')''', (app, app, app)).fetchone()[0]
            if type(maximum) is not int or not 0 <= maximum <= 999 or active >= maximum:
                return None
        lease = uuid4()
        connection.execute('''UPDATE memory_profile_extraction_jobs SET status=%s,lease_id=%s,
          lease_until=clock_timestamp()+interval '5 minutes',attempts=attempts+1,updated_at=clock_timestamp()
          WHERE window_id=%s''', ('extracting' if status == 'ready' else status, lease, window))
        return window, lease, 'delivering' if status == 'delivering' else 'extracting'


def _release(connection, window, lease, status, delay=0):
    with connection.transaction():
        return bool(connection.execute('''UPDATE memory_profile_extraction_jobs SET status=%s,lease_id=NULL,
          lease_until=NULL,next_attempt=clock_timestamp()+(%s * interval '1 second'),updated_at=clock_timestamp()
          WHERE window_id=%s AND lease_id=%s RETURNING window_id''', (status, delay, window, lease)).fetchone())


def _proposals(engine, snapshot, fields):
    sources = [{'id': source['id'], 'text': source['text']} for source in snapshot['sources']]
    if not sources:
        return {}
    if snapshot['extractor'] == 'hindsight':
        return extract_candidates(engine, snapshot['bank'], sources, fields)
    if snapshot['extractor'] != 'memobase':
        raise ValueError('invalid profile extractor')
    from services.memory.memobase_bridge import extract
    from services.memory.memobase_control import normalize_hints
    options = {name:os.environ[name] for name in (
        'MEMOBASE_LLM_API_KEY','MEMOBASE_LLM_BASE_URL','MEMOBASE_BEST_LLM_MODEL',
        'MEMOBASE_SUMMARY_LLM_MODEL','MEMOBASE_LLM_STYLE') if name in os.environ}
    hints = extract([{'id':source['id'],'text':source['text'],'at':source['at']}
                     for source in snapshot['sources']],
                    python=os.environ.get('MEMOBASE_CONTROL_PYTHON',''),
                    pythonpath=os.environ.get('MEMOBASE_CONTROL_PYTHONPATH',''),
                    database_url=os.environ.get('MEMOBASE_CONTROL_DATABASE_URL',''),
                    redis_url=os.environ.get('MEMOBASE_CONTROL_REDIS_URL',''), llm_options=options)
    return normalize_hints(engine, snapshot['bank'], sources, fields, hints)


def _sources_at_owner_version(connection, snapshot, baseline):
    """Only extract sources causally bound to the selected owner version.

    Intervening source invalidations may be certified by the owner; edits and
    erasure cannot. Missing baselines are never invented during a retry.
    """
    app, tenant, user, _ = snapshot['scope']
    sources = snapshot['sources']
    if not sources:
        return []
    rows = connection.execute('''SELECT source_id,source_rev,owner_version
      FROM memory_source_profile_baselines WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)
        AND source_id=ANY(%s)''', (app,tenant,user,[s['id'] for s in sources])).fetchall()
    versions = {(source, revision): value for source, revision, value in rows}
    # The recovery baseline already certifies every committed ancestor receipt
    # and the owner certifies later invalidations. A source admitted in that
    # ancestor may therefore cross those specific, accounted-for versions.
    admitted = set(connection.execute('''WITH RECURSIVE ancestors(window_id) AS (
        SELECT origin_window_id FROM memory_profile_recovery_baselines WHERE window_id=%s
        UNION
        SELECT b.origin_window_id FROM memory_profile_recovery_baselines b
          JOIN ancestors a ON b.window_id=a.window_id)
      SELECT p.source_id,p.source_rev FROM memory_profile_window_admissions p
        JOIN ancestors a USING(window_id) WHERE p.owner_version<=%s''',
        (snapshot['window'],baseline)).fetchall())
    certified = {}
    for value in set(versions.values()):
        if value == baseline:
            certified[value] = True
        elif value > baseline:
            certified[value] = False
        else:
            try:
                certified[value] = source_admission_version(app,tenant,user,value) == baseline
            except MutationConflict:
                certified[value] = False
    return [source for source in sources
            if (source['id'],source['revision']) in admitted
            or certified.get(versions.get((source['id'],source['revision'])), False)]


def _extract(connection, engine, window, lease):
    snapshot = capture(connection, window)
    app, tenant, user, _ = snapshot['scope']
    row = connection.execute('''SELECT config_revision,snapshot_bank,owner_version,dictionary_revision
      FROM memory_profile_extraction_jobs WHERE window_id=%s AND lease_id=%s''', (window, lease)).fetchone()
    if not row:
        return
    revision, fields = dictionary(app, tenant)
    had_baseline = row[2] is not None
    if row[2] is None:
        baseline = version(app, tenant, user)
        with connection.transaction():
            if capture(connection, window) != snapshot:
                raise ContactNotAuthorized()
            row = connection.execute('''UPDATE memory_profile_extraction_jobs SET config_revision=%s,snapshot_bank=%s,
              owner_version=%s,dictionary_revision=%s WHERE window_id=%s AND lease_id=%s AND owner_version IS NULL
              RETURNING config_revision,snapshot_bank,owner_version,dictionary_revision''',
              (snapshot['config_revision'], snapshot['bank'], baseline, revision, window, lease)).fetchone()
            if not row:
                return
    if row[0] != snapshot['config_revision'] and (row[1],row[3]) == (snapshot['bank'],revision):
        # A temporarily disabled integration may resume only against the same
        # authorized window and dictionary, retaining the owner's CAS history.
        certified = recovery_version(app,tenant,user,row[2])
        with connection.transaction():
            if capture(connection,window) != snapshot:
                raise ContactNotAuthorized()
            rebased=connection.execute('''UPDATE memory_profile_extraction_jobs
              SET config_revision=%s,owner_version=%s WHERE window_id=%s AND lease_id=%s
              AND status='extracting' AND config_revision=%s AND owner_version=%s
              AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_items WHERE window_id=%s)
              RETURNING config_revision,snapshot_bank,owner_version,dictionary_revision''',
              (snapshot['config_revision'],certified,window,lease,row[0],row[2],window)).fetchone()
            if not rebased:
                return
            row=rebased
    if (row[0], row[1], row[3]) != (snapshot['config_revision'], snapshot['bank'], revision):
        raise ContactNotAuthorized()
    recovered = connection.execute('SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s',
                                   (window,)).fetchone()
    if recovered:
        # Only the owner can establish that no user edit or erasure occurred
        # since the inherited baseline. A later concurrent edit still fails
        # the owner's CAS when each extracted item is delivered.
        certified = recovery_version(app,tenant,user,row[2])
        with connection.transaction():
            if capture(connection,window) != snapshot:
                raise ContactNotAuthorized()
            advanced = connection.execute('''UPDATE memory_profile_extraction_jobs SET owner_version=%s
              WHERE window_id=%s AND lease_id=%s AND owner_version=%s AND status='extracting'
              AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_items WHERE window_id=%s)
              RETURNING owner_version''',(certified,window,lease,row[2],window)).fetchone()
            if not advanced:
                return
            row = (row[0],row[1],advanced[0],row[3])
    elif had_baseline:
        # A pre-upgrade or retried worker may already have pinned a version
        # but crashed before creating any delivery intent. Advancing that pin
        # is safe only across an owner-certified complete sequence and only
        # before any item exists. Submitted/unknown intents require fencing and
        # must never be rebased by this path.
        certified = source_admission_version(app,tenant,user,row[2])
        if certified != row[2]:
            with connection.transaction():
                if capture(connection,window) != snapshot:
                    raise ContactNotAuthorized()
                advanced = connection.execute('''UPDATE memory_profile_extraction_jobs SET owner_version=%s
                  WHERE window_id=%s AND lease_id=%s AND owner_version=%s AND status='extracting'
                  AND NOT EXISTS (SELECT 1 FROM memory_profile_extraction_items WHERE window_id=%s)
                  RETURNING owner_version''',(certified,window,lease,row[2],window)).fetchone()
                if not advanced:
                    return
                row = (row[0],row[1],advanced[0],row[3])
    eligible = _sources_at_owner_version(connection, snapshot, row[2])
    proposals = _proposals(engine, snapshot | {'sources': eligible}, fields)
    with connection.transaction():
        current = connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs
          WHERE window_id=%s AND lease_id=%s AND status='extracting' FOR UPDATE''', (window, lease)).fetchone()
        if not current:
            return
        items = [(source, item) for source, group in proposals.items() for item in group]
        proofs = issue_window(connection, snapshot, proposals, fields)
        if len(items) != len(proofs):
            raise ValueError('proof count mismatch')
        included = {(source['id'],source['revision']) for source in eligible}
        for source in snapshot['sources']:
            if (source['id'],source['revision']) in included:
                continue
            exists = connection.execute('''SELECT 1 FROM memory_source_profile_baselines
              WHERE (source_id,source_rev,app_id,tenant_id,user_id)=(%s,%s,%s,%s,%s)''',
              (source['id'],source['revision'],app,tenant,user)).fetchone()
            connection.execute('''INSERT INTO memory_profile_extraction_exclusions
              (window_id,source_id,source_rev,reason) VALUES (%s,%s,%s,%s)
              ON CONFLICT DO NOTHING''', (window,source['id'],source['revision'],
              'owner_version_changed' if exists else 'missing_baseline'))
        for source in eligible:
            connection.execute('''INSERT INTO memory_profile_window_admissions
              (window_id,source_id,source_rev,owner_version) VALUES (%s,%s,%s,%s)
              ON CONFLICT DO NOTHING''', (window,source['id'],source['revision'],row[2]))
        # A rebuilt window can contain sources whose exact fact was already
        # accepted from an earlier window. Proof IDs are stable for the full
        # source revision and fact. Avoid treating the same proof as new
        # independent evidence, including across several recovery generations.
        admitted = {row[0] for row in connection.execute('''WITH RECURSIVE ancestors(window_id) AS (
            SELECT origin_window_id FROM memory_profile_recovery_baselines WHERE window_id=%s
            UNION
            SELECT b.origin_window_id FROM memory_profile_recovery_baselines b
              JOIN ancestors a ON b.window_id=a.window_id)
          SELECT i.proof_id FROM memory_profile_extraction_items i JOIN ancestors a USING(window_id)
            WHERE i.receipt IS NOT NULL
          UNION
          SELECT b.proof_id FROM memory_profile_extraction_item_bases b
            JOIN memory_profile_extraction_items i USING(window_id,ordinal)
            JOIN ancestors a USING(window_id) WHERE i.receipt IS NOT NULL''',(window,)).fetchall()}
        by_source = {source['id']: source for source in snapshot['sources']}
        # One owner claim may have several independent source proofs. Group
        # only identical complete facts, preserving first-seen order and never
        # persisting arbitrary source text in the queue.
        groups = {}
        for (source, item), bound in zip(items, proofs):
            if bound['evidence']['proof'] in admitted:
                continue
            key = json.dumps(bound['fact'], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
            groups.setdefault(key, []).append((source, item, bound))
        for ordinal, group in enumerate(groups.values()):
            source, item, bound = group[0]
            connection.execute('''INSERT INTO memory_profile_extraction_items
              (window_id,ordinal,source_id,source_revision,field,start_offset,end_offset,proof_id,owner_key,owner_version,fact_kind,normalized_value,owner_protocol)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'extract-v1')''',
              (window, ordinal, source, by_source[source]['revision'], item['field'], item['start'], item['end'],
               bound['evidence']['proof'], new_id('extract'), row[2] + ordinal, bound['fact']['kind'],
               item.get('normalized')))
            for source, item, bound in group[1:]:
                connection.execute('''INSERT INTO memory_profile_extraction_item_bases
                  (window_id,ordinal,source_id,source_revision,start_offset,end_offset,proof_id,uses_normalized)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (window, ordinal, source, by_source[source]['revision'], item['start'], item['end'],
                   bound['evidence']['proof'], 'normalized' in item))
        connection.execute('''UPDATE memory_profile_extraction_jobs SET status=%s,lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp(),updated_at=clock_timestamp() WHERE window_id=%s AND lease_id=%s''',
          ('delivering' if groups else 'done', window, lease))


def _deliver(connection, window, lease):
    snapshot = capture(connection, window)
    app, tenant, user, _ = snapshot['scope']
    row = connection.execute('''SELECT j.config_revision,j.snapshot_bank,i.ordinal,i.source_id,i.source_revision,
      i.field,i.start_offset,i.end_offset,i.proof_id,i.owner_key,i.owner_version,i.fact_kind,i.normalized_value,i.owner_protocol
      FROM memory_profile_extraction_jobs j JOIN memory_profile_extraction_items i USING(window_id)
      WHERE j.window_id=%s AND j.lease_id=%s AND i.receipt IS NULL ORDER BY i.ordinal LIMIT 1''',
      (window, lease)).fetchone()
    if not row:
        _release(connection, window, lease, 'done')
        return
    config_revision, bank, ordinal, source_id, source_revision, field, start, end, proof, owner_key, baseline, kind, normalized, protocol = row
    if config_revision != snapshot['config_revision'] and bank == snapshot['bank']:
        with connection.transaction():
            if capture(connection,window) != snapshot:
                raise ContactNotAuthorized()
            updated=connection.execute('''UPDATE memory_profile_extraction_jobs SET config_revision=%s
              WHERE window_id=%s AND lease_id=%s AND status='delivering' AND config_revision=%s
              RETURNING config_revision''',(snapshot['config_revision'],window,lease,config_revision)).fetchone()
            if not updated:
                return
            config_revision=updated[0]
    if (config_revision, bank) != (snapshot['config_revision'], snapshot['bank']):
        raise ContactNotAuthorized()
    pending = connection.execute('''SELECT ordinal,owner_key,owner_version FROM memory_profile_intent_rebase_pending
      WHERE window_id=%s''', (window,)).fetchone()
    if pending:
        if pending != (ordinal,owner_key,baseline):
            raise MutationConflict('invalid rebase intention')
        _reconcile_intent(connection, snapshot, lease, pending, kind, protocol)
        return
    source = next((s for s in snapshot['sources'] if s['id'] == source_id and s['revision'] == source_revision), None)
    if source is None or not 0 <= start < end <= len(source['text']):
        raise ContactNotAuthorized()
    fact = {'field': field, 'value': normalized if normalized is not None else source['text'][start:end], 'kind': kind}
    proofs = [proof]
    extras = connection.execute('''SELECT source_id,source_revision,start_offset,end_offset,proof_id,uses_normalized
      FROM memory_profile_extraction_item_bases WHERE window_id=%s AND ordinal=%s ORDER BY source_id''',
      (window, ordinal)).fetchall()
    sources = {(s['id'],s['revision']):s for s in snapshot['sources']}
    for extra_id, extra_revision, extra_start, extra_end, extra_proof, uses_normalized in extras:
        extra = sources.get((extra_id,extra_revision))
        if (extra is None or not 0 <= extra_start < extra_end <= len(extra['text'])
                or not uses_normalized and extra['text'][extra_start:extra_end] != fact['value']):
            raise ContactNotAuthorized()
        proofs.append(extra_proof)
    command = {'expected_profile_version': baseline,
               'input': {'fact': fact, 'basis': {'type': 'memory', 'proofs': proofs}}}
    try:
        receipt = submit(app, tenant, user, command, owner_key, protocol=protocol)
    except MutationConflict:
        with connection.transaction():
            current=connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs j
              JOIN memory_profile_extraction_items i USING(window_id)
              WHERE j.window_id=%s AND j.lease_id=%s AND j.status='delivering'
                AND i.ordinal=%s AND i.owner_key=%s AND i.owner_version=%s
                AND i.receipt IS NULL AND NOT i.fenced FOR UPDATE OF j,i''',
              (window,lease,ordinal,owner_key,baseline)).fetchone()
            if current:
                connection.execute('''INSERT INTO memory_profile_intent_rebase_pending
                  (window_id,ordinal,owner_key,owner_version) VALUES (%s,%s,%s,%s)
                  ON CONFLICT DO NOTHING''',(window,ordinal,owner_key,baseline))
                _release(connection,window,lease,'delivering')
        return
    expected_states = ('candidate',) if kind == 'hypothesis' else ('active', 'disputed')
    if (receipt['profile_version'] != baseline + 1 or receipt['revision'] < 1
            or protocol == 'durable-v1' and receipt['revision'] != 1 or receipt['state'] not in expected_states):
        raise ValueError('invalid candidate receipt')
    with connection.transaction():
        row = connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs
          WHERE window_id=%s AND lease_id=%s AND status='delivering' FOR UPDATE''', (window, lease)).fetchone()
        if not row:
            return
        connection.execute('''UPDATE memory_profile_extraction_items SET receipt=%s
          WHERE window_id=%s AND ordinal=%s AND receipt IS NULL''', (Jsonb(receipt), window, ordinal))
        connection.execute('''UPDATE memory_profile_extraction_jobs SET lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp(),updated_at=clock_timestamp() WHERE window_id=%s AND lease_id=%s''',
          (window, lease))


def _reconcile_intent(connection, snapshot, lease, pending, kind, protocol):
    """Fence an uncertain key before replacing it, and preserve its history."""
    window=snapshot['window']
    app,tenant,user,_=snapshot['scope']
    ordinal,key,baseline=pending
    result=fence_extraction(app,tenant,user,key,protocol=protocol)
    receipt=result['receipt']
    states=('candidate',) if kind=='hypothesis' else ('active','disputed')
    if result['state']=='committed':
        if (receipt['profile_version'] != baseline+1 or receipt['revision'] < 1
                or protocol=='durable-v1' and receipt['revision'] != 1 or receipt['state'] not in states):
            raise ValueError('invalid reconciled receipt')
        certified=None
    elif result['state']=='fenced':
        try:
            certified=source_admission_version(app,tenant,user,baseline)
        except MutationConflict:
            certified=None
    else:
        certified=None
    with connection.transaction():
        if capture(connection,window) != snapshot:
            raise ContactNotAuthorized()
        current=connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs j
          JOIN memory_profile_extraction_items i USING(window_id)
          JOIN memory_profile_intent_rebase_pending p USING(window_id)
          WHERE j.window_id=%s AND j.lease_id=%s AND j.status='delivering'
            AND (i.ordinal,i.owner_key,i.owner_version)=(%s,%s,%s)
            AND (p.ordinal,p.owner_key,p.owner_version)=(%s,%s,%s)
            AND i.receipt IS NULL AND NOT i.fenced FOR UPDATE OF j,i,p''',
          (window,lease,ordinal,key,baseline,ordinal,key,baseline)).fetchone()
        if not current:
            return
        if result['state']=='committed':
            connection.execute('''UPDATE memory_profile_extraction_items SET receipt=%s
              WHERE window_id=%s AND ordinal=%s''',(Jsonb(receipt),window,ordinal))
        elif certified is not None and certified>baseline:
            # Later items have not been submitted: delivery is strictly serial.
            if connection.execute('''SELECT 1 FROM memory_profile_extraction_items
              WHERE window_id=%s AND ordinal>%s AND (receipt IS NOT NULL OR fenced
                OR owner_version<>%s+(ordinal-%s)) LIMIT 1''',
              (window,ordinal,baseline,ordinal)).fetchone():
                raise MutationConflict('invalid subsequent intention')
            replacement=new_id('extract')
            connection.execute('''INSERT INTO memory_profile_intent_rebases
              (window_id,ordinal,old_key,old_version,new_key,new_version) VALUES (%s,%s,%s,%s,%s,%s)''',
              (window,ordinal,key,baseline,replacement,certified))
            connection.execute('''UPDATE memory_profile_extraction_items SET owner_version=%s+(ordinal-%s),
              owner_key=CASE WHEN ordinal=%s THEN %s ELSE owner_key END
              WHERE window_id=%s AND ordinal>=%s''',
              (certified,ordinal,ordinal,replacement,window,ordinal))
        else:
            _release(connection,window,lease,'conflict')
            return
        connection.execute('DELETE FROM memory_profile_intent_rebase_pending WHERE window_id=%s',(window,))
        _release(connection,window,lease,'delivering')


def run_once(connection, engine):
    if not connection.autocommit:
        raise ValueError('profile extraction worker requires autocommit')
    from services.memory.profile_recovery_reconcile import run_once as reconcile_once
    reconcile_once(connection)
    schedule(connection)
    claim = _claim(connection)
    if not claim:
        return False
    window, lease, action = claim
    try:
        if action == 'extracting':
            _extract(connection, engine, window, lease)
        else:
            _deliver(connection, window, lease)
    except MutationConflict:
        _release(connection, window, lease, 'conflict')
    except ContactNotAuthorized:
        with connection.transaction():
            state=connection.execute('''SELECT a.config FROM applications a
              JOIN memory_engine_windows w ON w.app_id=a.app_id WHERE w.window_id=%s FOR SHARE OF a''',
              (window,)).fetchone()
            config=state[0] if state else {}
            enabled=(config.get('profile_integration') is True
                     and isinstance(config.get('profile_evidence'),dict)
                     and config['profile_evidence'].get('enabled') is True
                     and isinstance(config.get('profile_extraction'),dict)
                     and config['profile_extraction'].get('enabled') is True)
            retry=not enabled
            if enabled:
                # A disable/enable cycle can finish during a model call. Only
                # retry after independently proving that the current window is
                # authorized and its configuration differs from the pinned one.
                try:
                    current=capture(connection,window)
                except ContactNotAuthorized:
                    pass
                else:
                    job=connection.execute('''SELECT config_revision FROM memory_profile_extraction_jobs
                      WHERE window_id=%s AND lease_id=%s''',(window,lease)).fetchone()
                    retry=bool(job and job[0] != current['config_revision'])
            _release(connection, window, lease, action if retry else 'retired', 10 if retry else 0)
    except MutationRejected as error:
        # A revoked or rotated owner credential may be repaired later. Keep the
        # same intent and version; a subsequent attempt still rechecks source.
        if error.args and error.args[0] in (400, 422):
            _release(connection, window, lease, 'retired')
        else:
            _release(connection, window, lease, action, 60)
    except Exception:
        # Never log engine/owner bodies, which can contain private text.
        _release(connection, window, lease, action, 10)
    return True


def main():
    import logging
    import os
    import signal
    import time
    import psycopg
    from services.common.migrate import verify_migrations
    from services.memory.hindsight import Hindsight

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False
    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    engine = Hindsight(os.environ['HINDSIGHT_API_URL'])
    while not stopping:
        try:
            with psycopg.connect(os.environ.get('DATABASE_URL', ''), autocommit=True, connect_timeout=5) as connection:
                verify_migrations(connection, 'memory')
                while not stopping:
                    if not run_once(connection, engine):
                        time.sleep(1)
        except (psycopg.Error, OSError, ValueError):
            logging.error('Profile extraction worker unavailable; retrying')
            if not stopping:
                time.sleep(5)


if __name__ == '__main__':
    main()
