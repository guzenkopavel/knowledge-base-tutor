"""Durably extract profile candidates and delegate them to their owner."""
import json
import os
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.memory.profile_dictionary_client import fetch as dictionary
from services.memory.profile_extraction import extract_candidates, normalize_candidates
from services.memory.profile_evidence import _digest, _source, _valid_source
from services.memory.profile_source_relations import dependent_pairs
from services.memory.profile_utterance import utterance_words
from services.memory.profile_extraction_windows import capture, issue_window
from services.memory.profile_mutation_client import (MutationConflict, MutationRejected, fence_extraction, recovery_version,
                                                      source_admission_version, submit, version, extraction_proof_present)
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


def _remove_same_scope_repeats(connection, snapshot, proposals, fields, baseline, engine):
    """Suppress dependent restatements only while the owner retains their proof.

    Check owner membership at the pinned version, so a new source after profile
    erasure is not suppressed by an old receipt. This is an exact-text guard
    within the same user and scene, across authorized principals, branches,
    pairs, channels and permitted audiences. The model only sees authorized
    source text in the private extraction snapshot; an uncertain comparison
    is not independent.
    """
    app,tenant,user,_=snapshot['scope']
    sources={source['id']:source for source in snapshot['sources']}
    filtered={}
    for source_id,items in proposals.items():
        source=sources[source_id]
        facts=normalize_candidates(source['text'],items,fields)
        for item,fact in zip(items,facts):
            rows=connection.execute('''SELECT p.proof_id,p.source_id,p.source_revision,
                COALESCE(r.event#>>'{data,text}',r.event#>>'{inline,text}'),
                (old.session_id=current.session_id AND old.seq<current.seq)
                OR (old.session_id<>current.session_id AND
                    memory_knowledge_time(r.commit_transaction)<memory_knowledge_time(new_revision.commit_transaction))
              FROM memory_profile_proofs p
              JOIN memory_event_sources old ON old.service_id=p.source_id
              JOIN memory_event_sources current ON current.service_id=%s
              JOIN memory_sessions old_session ON old_session.session_id=old.session_id
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                (old.app_id,old.tenant_id,old.user_id,old.persona_id,old.principal,old.scene_key,old.branch,old.source_id,p.source_revision)
              JOIN memory_event_revisions new_revision ON
                (new_revision.app_id,new_revision.tenant_id,new_revision.user_id,new_revision.persona_id,
                 new_revision.principal,new_revision.scene_key,new_revision.branch,new_revision.source_id,new_revision.source_rev)=
                (current.app_id,current.tenant_id,current.user_id,current.persona_id,current.principal,
                 current.scene_key,current.branch,current.source_id,current.current_rev)
              WHERE (p.app_id,p.tenant_id,p.user_id)=(%s,%s,%s)
                AND (old.app_id,old.tenant_id,old.user_id,old.scene_key)=
                    (current.app_id,current.tenant_id,current.user_id,
                     current.scene_key)
                AND (old_session.audience<>'group' OR EXISTS (SELECT 1 FROM applications a
                  WHERE a.app_id=old.app_id AND a.config->'profile_evidence'->'allow_group_source'='true'::jsonb))
                AND ((old.session_id=current.session_id AND old.seq<current.seq)
                  OR (old.session_id<>current.session_id AND
                      memory_knowledge_time(r.commit_transaction)<memory_knowledge_time(new_revision.commit_transaction))
                  OR EXISTS (SELECT 1 FROM memory_profile_proof_predecessors parent
                    WHERE parent.proof_id=p.proof_id AND parent.source_id=current.service_id
                      AND parent.source_revision=current.current_rev))
                AND p.value_hash=%s
                -- An independently authored utterance after a committed
                -- revocation is new input even if the owner's stale claim
                -- still mentions the old proof. Unknown historical order and
                -- equal timestamps remain conservative.
                AND NOT EXISTS (SELECT 1 FROM memory_profile_source_notices n
                  WHERE n.dependency_id=p.dependency_id
                    AND n.action IN ('forgotten','corrected','rewound')
                    AND n.commit_transaction IS NOT NULL
                    AND memory_knowledge_time(n.commit_transaction)<
                        memory_knowledge_time(new_revision.commit_transaction))
                AND NOT EXISTS (SELECT 1 FROM memory_profile_source_lifecycle l
                  WHERE (l.source_id,l.source_revision)=(p.source_id,p.source_revision)
                    AND memory_knowledge_time(l.commit_transaction)<
                        memory_knowledge_time(new_revision.commit_transaction))
                AND (EXISTS (SELECT 1 FROM memory_profile_extraction_items i
                      WHERE i.proof_id=p.proof_id)
                  OR EXISTS (SELECT 1 FROM memory_profile_extraction_item_bases b
                      JOIN memory_profile_extraction_items i USING (window_id,ordinal)
                      WHERE b.proof_id=p.proof_id))
              ORDER BY p.created_at,p.proof_id LIMIT 65''',
              (source_id,app,tenant,user,_digest(fact,{}))).fetchall()
            if len(rows)>64:
                raise ValueError('too many previous extraction proofs')
            comparisons=[]
            duplicate=False
            for proof,old_id,old_revision,old_text,old_is_earlier in rows:
                if not extraction_proof_present(app,tenant,user,proof,baseline):
                    continue
                if not isinstance(old_text,str):
                    raise ValueError('invalid previous extraction source')
                # A mechanically identical earlier utterance is a replay even
                # if its source was revoked after the new utterance arrived.
                # This local comparison never sends the old text to a model.
                if utterance_words(old_text)==utterance_words(source['text']):
                    duplicate=True
                    break
                old_source=_source(connection,app,tenant,user,old_id,old_revision)
                if not _valid_source(old_source,user,old_revision) or not old_source[4]:
                    # An owner receipt may outlive the source until its notice
                    # is processed. Do not send revoked text or suppress a
                    # surviving source just because that stale receipt exists.
                    continue
                earlier,later=(old_text,source['text']) if old_is_earlier else (source['text'],old_text)
                comparisons.append({'earlier':earlier,'later':later,'fact':fact})
            if duplicate or (comparisons and dependent_pairs(engine,snapshot['bank'],comparisons)):
                continue
            filtered.setdefault(source_id,[]).append(item)
    return filtered


def _repeat_predecessors(connection, snapshot, proposals, baseline, fields, engine):
    """Find earlier owner-admitted sources relevant to each proposed fact.

    Their source revisions remain dependencies even when their own window has
    not run yet. A committed invalidation before the new utterance starts a
    new chain; unknown historical ordering stays conservative.
    """
    app,tenant,user,_=snapshot['scope']
    by_id={source['id']:source for source in snapshot['sources']}
    result={}
    reviewed=set()
    for source_id in proposals:
        source=by_id[source_id]
        rows=connection.execute('''SELECT old.service_id,r.source_rev,
            COALESCE(r.event#>>'{data,text}',r.event#>>'{inline,text}')
          FROM memory_event_sources old JOIN memory_sessions os ON os.session_id=old.session_id
          JOIN memory_event_revisions r ON
            (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)=
            (old.app_id,old.tenant_id,old.user_id,old.persona_id,old.principal,old.scene_key,old.branch,old.source_id)
          JOIN memory_event_sources current ON current.service_id=%s
          JOIN memory_event_revisions nr ON
            (nr.app_id,nr.tenant_id,nr.user_id,nr.persona_id,nr.principal,nr.scene_key,nr.branch,nr.source_id,nr.source_rev)=
            (current.app_id,current.tenant_id,current.user_id,current.persona_id,current.principal,
             current.scene_key,current.branch,current.source_id,current.current_rev)
          WHERE (old.app_id,old.tenant_id,old.user_id,old.scene_key)=
                (current.app_id,current.tenant_id,current.user_id,current.scene_key)
            AND (os.audience<>'group' OR EXISTS (SELECT 1 FROM applications a
              WHERE a.app_id=old.app_id AND a.config->'profile_evidence'->'allow_group_source'='true'::jsonb))
            AND old.service_id<>current.service_id
            AND ((old.session_id=current.session_id AND old.seq<current.seq)
              OR (old.session_id<>current.session_id AND memory_knowledge_time(r.commit_transaction)<memory_knowledge_time(nr.commit_transaction)))
            AND memory_knowledge_time(r.commit_transaction)<=memory_knowledge_time(nr.commit_transaction)
            AND r.event#>>'{meta,role}'='user' AND r.event#>>'{meta,speaker}'=old.user_id
            AND r.event#>>'{meta,origin}'='conversation' AND r.event#>>'{data,kind}'='message'
            AND r.event#>>'{data,stage}'='final_input'
            AND NOT EXISTS (SELECT 1 FROM memory_profile_source_lifecycle l
              WHERE l.source_id=old.service_id AND l.source_revision=r.source_rev
                AND memory_knowledge_time(l.commit_transaction)<memory_knowledge_time(nr.commit_transaction))
            -- An earlier repeat whose own predecessor was already revoked
            -- cannot pull new input after that revocation back into the old
            -- chain. Its proof is no longer an independent starting point.
            AND NOT EXISTS (SELECT 1 FROM memory_profile_proofs prior
              JOIN memory_profile_proof_predecessors ancestor ON ancestor.proof_id=prior.proof_id
              JOIN memory_profile_source_lifecycle l ON
                (l.source_id,l.source_revision)=(ancestor.source_id,ancestor.source_revision)
              WHERE prior.source_id=old.service_id AND prior.source_revision=r.source_rev
                AND memory_knowledge_time(l.commit_transaction)<memory_knowledge_time(nr.commit_transaction))
          ORDER BY memory_knowledge_time(r.commit_transaction),old.service_id,r.source_rev''',
          (source_id,)).fetchall()
        candidates=[{'id':sid,'revision':rev} for sid,rev,_ in rows]
        eligible=_sources_at_owner_version(connection,snapshot | {'sources':candidates},baseline)
        allowed={(item['id'],item['revision']) for item in eligible}
        sources=[]
        for sid,rev,old_text in rows:
            if (sid,rev) not in allowed:
                continue
            if not isinstance(old_text,str):
                raise ValueError('invalid predecessor text')
            same=utterance_words(old_text)==utterance_words(source['text'])
            if same:
                sources.append((sid,rev,old_text,'same'))
                continue
            old_source=_source(connection,app,tenant,user,sid,rev)
            # Never send revoked text to a model or silently regard an
            # unreviewable source as independent. The job is held in conflict
            # until its provenance can be resolved; later user messages made
            # after the revocation are excluded by the lifecycle query above.
            state='available' if _valid_source(old_source,user,rev) and old_source[4] else 'unknown'
            sources.append((sid,rev,old_text,state))
        facts=normalize_candidates(source['text'],proposals[source_id],fields)
        for index,fact in enumerate(facts):
            dependencies=[]
            comparisons=[]
            compared=[]
            for sid,rev,old_text,state in sources:
                if state=='same':
                    dependencies.append((sid,rev))
                    continue
                if state=='unknown':
                    review=connection.execute('''SELECT 1 FROM memory_profile_independence_reviews
                      WHERE (later_source_id,later_revision,earlier_source_id,earlier_revision,fact_hash)=
                            (%s,%s,%s,%s,%s)''',
                      (source_id,source['revision'],sid,rev,_digest(fact,{}))).fetchone()
                    if not review:
                        raise MutationConflict('source independence cannot be verified')
                    continue
                comparisons.append({'earlier':old_text,'later':source['text'],'fact':fact})
                compared.append((sid,rev))
            dependent=dependent_pairs(engine,snapshot['bank'],comparisons)
            dependencies.extend(compared[i] for i in sorted(dependent))
            reviewed.update((source_id,source['revision'],sid,rev,_digest(fact,{}))
                            for i,(sid,rev) in enumerate(compared) if i not in dependent)
            result[(source_id,index)]=dependencies
    result[('__reviewed__',0)]=list(reviewed)
    return result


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
    from services.memory.agent_actions import extract_actions, store_actions
    actions = extract_actions(connection, engine, snapshot)
    eligible = _sources_at_owner_version(connection, snapshot, row[2])
    proposals = _proposals(engine, snapshot | {'sources': eligible}, fields)
    proposals = _remove_same_scope_repeats(connection,snapshot,proposals,fields,row[2],engine)
    predecessors = _repeat_predecessors(connection,snapshot,proposals,row[2],fields,engine)
    with connection.transaction():
        current = connection.execute('''SELECT 1 FROM memory_profile_extraction_jobs
          WHERE window_id=%s AND lease_id=%s AND status='extracting' FOR UPDATE''', (window, lease)).fetchone()
        if not current:
            return
        items = [(source, item) for source, group in proposals.items() for item in group]
        proofs = issue_window(connection, snapshot, proposals, fields)
        store_actions(connection, window, actions)
        for later,later_revision,source_id,revision,fact_hash in predecessors.get(('__reviewed__',0),[]):
            old_source=_source(connection,app,tenant,user,source_id,revision)
            if not _valid_source(old_source,user,revision) or not old_source[4]:
                raise ContactNotAuthorized()
            connection.execute('''INSERT INTO memory_profile_independence_reviews
              (later_source_id,later_revision,earlier_source_id,earlier_revision,fact_hash)
              VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
              (later,later_revision,source_id,revision,fact_hash))
        if len(items) != len(proofs):
            raise ValueError('proof count mismatch')
        source_indexes={}
        for (source,_),bound in zip(items,proofs):
            index=source_indexes.get(source,0)
            source_indexes[source]=index+1
            for predecessor,revision in predecessors.get((source,index),[]):
                connection.execute('''INSERT INTO memory_profile_proof_predecessors
                  (proof_id,source_id,source_revision) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''',
                  (bound['evidence']['proof'],predecessor,revision))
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


def _deliver(connection, window, lease, engine=None):
    snapshot = capture(connection, window)
    app, tenant, user, _ = snapshot['scope']
    row = connection.execute('''SELECT j.config_revision,j.snapshot_bank,i.ordinal,i.source_id,i.source_revision,
      i.field,i.start_offset,i.end_offset,i.proof_id,i.owner_key,i.owner_version,i.fact_kind,i.normalized_value,i.owner_protocol
      FROM memory_profile_extraction_jobs j JOIN memory_profile_extraction_items i USING(window_id)
      WHERE j.window_id=%s AND j.lease_id=%s AND i.receipt IS NULL ORDER BY i.ordinal LIMIT 1''',
      (window, lease)).fetchone()
    if not row:
        from services.memory.window_supersession import reconcile_window
        reconcile_window(connection, snapshot, lease, engine)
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
            _deliver(connection, window, lease, engine)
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
