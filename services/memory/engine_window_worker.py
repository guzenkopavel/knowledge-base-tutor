"""Durable preparation of isolated Hindsight consolidation windows.

No generated material from this bank is exposed by this module.  In particular,
the `retained` state alone is not an authorization to disclose a summary.
"""
from uuid import uuid4

from services.memory.engine_queue import source_state
from services.memory.engine_windows import window_current
from services.memory.engine_windows import capture_window, store_window
from services.memory.hindsight import SubmissionNotSent


def schedule_window(connection):
    """Schedule one due bank using the owning application's explicit policy.

    Settings: ``consolidation`` = {enabled, threshold, interval_seconds,
    window_size}. Invalid or absent settings disable scheduling. The app row
    serializes competing schedulers and future quota claims.
    """
    with connection.transaction():
        row = connection.execute('''SELECT j.app_id,j.tenant_id,j.user_id,j.persona_id,j.bank_id,a.config
          FROM memory_engine_jobs j JOIN applications a ON a.app_id=j.app_id
          -- Published count is only an upper bound. Do not spend a scheduler
          -- slot on banks that cannot reach the configured threshold even
          -- before capture_window checks membership and current authority.
          JOIN (SELECT bank_id, count(*) AS published FROM memory_engine_jobs
                WHERE status='published' GROUP BY bank_id) counts ON counts.bank_id=j.bank_id
          LEFT JOIN memory_engine_window_schedule s ON
           (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.bank_id)=
           (j.app_id,j.tenant_id,j.user_id,j.persona_id,j.bank_id)
          WHERE j.status='published' AND a.config->'consolidation'->'enabled'='true'::jsonb
            AND counts.published >= CASE
              WHEN NOT (a.config->'consolidation' ? 'threshold') THEN 2
              WHEN jsonb_typeof(a.config#>'{consolidation,threshold}')='number'
                AND (a.config#>>'{consolidation,threshold}') ~ '^[0-9]{1,2}$'
                THEN (a.config#>>'{consolidation,threshold}')::integer
              ELSE 1 END
            AND (s.next_scan IS NULL OR s.next_scan<=statement_timestamp())
          ORDER BY COALESCE(s.next_scan,'-infinity'::timestamptz),j.created_at,j.job_id
          FOR UPDATE OF a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return False
        app,tenant,user,persona,bank,config = row
        settings = config.get('consolidation')
        if not isinstance(settings,dict):
            return False
        threshold = settings.get('threshold',2)
        interval = settings.get('interval_seconds',3600)
        size = settings.get('window_size',32)
        if (type(threshold) is not int or type(interval) is not int or type(size) is not int
                or not 1 <= threshold <= size <= 32 or not 1 <= interval <= 2592000):
            # Invalid configuration is closed, with a delayed retry so that a
            # broken app cannot monopolize the scheduler.
            interval = 60
            valid = False
        else:
            valid = True
        scope = (app,tenant,user,persona)
        connection.execute('''INSERT INTO memory_engine_window_schedule
          (app_id,tenant_id,user_id,persona_id,bank_id,next_scan)
          VALUES (%s,%s,%s,%s,%s,clock_timestamp()+(%s * interval '1 second'))
          ON CONFLICT (app_id,tenant_id,user_id,persona_id,bank_id) DO UPDATE
            SET next_scan=excluded.next_scan''', scope+(bank,interval))
        if valid:
            window = capture_window(connection,scope,bank,size,unassigned=True,minimum=threshold)
            if window:
                enqueue_window(connection,window)
        return True


def _queue_recovery(connection, window):
    connection.execute('''INSERT INTO memory_engine_window_recovery(window_id)
      VALUES (%s) ON CONFLICT(window_id) DO UPDATE SET completed_at=NULL,next_attempt=clock_timestamp()''',
      (window,))


def recover_window(connection):
    """Rebuild a retired manifest from still-authorized, otherwise unassigned sources.

    A recovery may inherit a pinned profile version if no delivery intent was
    created, or if every intent has a contiguous, durable owner receipt.
    Unknown outcomes remain fenced until they can be reconciled.
    """
    with connection.transaction():
        row = connection.execute('''SELECT q.window_id,w.app_id,w.tenant_id,w.user_id,w.persona_id,w.bank_id,a.config,a.config_revision
          FROM memory_engine_window_recovery q JOIN memory_engine_windows w USING(window_id)
          JOIN applications a ON a.app_id=w.app_id JOIN memory_engine_window_runs r USING(window_id)
          WHERE q.completed_at IS NULL AND q.next_attempt<=clock_timestamp() AND r.status IN ('cleaned','skipped')
          ORDER BY q.next_attempt,q.created_at FOR UPDATE OF q,a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return False
        old,app,tenant,user,persona,bank,config,config_revision = row
        settings=config.get('consolidation')
        if not isinstance(settings,dict) or settings.get('enabled') is not True:
            connection.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '60 seconds' WHERE window_id=%s",(old,))
            return True
        members=connection.execute('''SELECT m.job_id,m.source_rev,j.status FROM memory_engine_window_members m
          JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s ORDER BY m.job_id FOR SHARE OF j''',
          (old,)).fetchall()
        eligible=[]
        epoch=None
        pending=False
        for job,revision,status in members:
            state,_,current_epoch=source_state(connection,job)
            if state in ('retired','unsupported'):
                continue
            if state=='paused' or status!='published':
                pending=True
                continue
            from services.memory.engine_queue import published_authority_current
            if not published_authority_current(connection,job):
                pending=True
                continue
            assigned=connection.execute('''SELECT 1 FROM memory_engine_window_members m
              JOIN memory_engine_window_runs r USING(window_id) WHERE m.job_id=%s
              AND r.status NOT IN ('cleaned','skipped') LIMIT 1''',(job,)).fetchone()
            if assigned:
                continue
            if epoch is not None and epoch != current_epoch:
                raise ValueError('inconsistent policy epoch')
            epoch=current_epoch
            eligible.append((job,revision))
        if eligible:
            window=store_window(connection,(app,tenant,user,persona),bank,eligible,epoch)
            # An unchanged manifest can reuse its original ID after a retired
            # bank. Remember whether a profile fence already existed before
            # creating the temporary recovery exclusion below.
            pristine_same_window = window == old and not connection.execute('''
              SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s
              UNION ALL SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s
              UNION ALL SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s
              UNION ALL SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s LIMIT 1''',
              (old,old,old,old)).fetchone()
            connection.execute('''INSERT INTO memory_profile_recovery_exclusions(window_id)
              VALUES (%s) ON CONFLICT DO NOTHING''',(window,))
            if not enqueue_window(connection,window):
                # The same immutable manifest may have been retired earlier;
                # its prior bank was fenced and must never be reused.
                connection.execute('''UPDATE memory_engine_window_runs SET status='ready',snapshot_bank=%s,
                  retain_operation=%s,consolidation_operation=NULL,summary_operation=NULL,retry_after_cleanup=false,
                  lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
                  WHERE window_id=%s AND status IN ('cleaned','skipped')''',
                  ('snap-'+window.removeprefix('window-')+'-'+uuid4().hex,uuid4(),window))
            if window != old:
                # The owner version must never be refreshed to a later user
                # edit or erasure. Only confirmed consecutive owner receipts
                # may advance the original CAS baseline.
                baseline=connection.execute('''SELECT owner_version,dictionary_revision,config_revision,status
                  FROM memory_profile_extraction_jobs WHERE window_id=%s
                  AND status IN ('ready','extracting','retired','done') AND owner_version IS NOT NULL
                  AND dictionary_revision IS NOT NULL AND config_revision IS NOT NULL
                  FOR UPDATE''',(old,)).fetchone()
                if baseline:
                    original,dictionary,revision,status=baseline
                    items=connection.execute('''SELECT ordinal,owner_version,receipt
                      FROM memory_profile_extraction_items WHERE window_id=%s ORDER BY ordinal FOR SHARE''',
                      (old,)).fetchall()
                    confirmed = (not items or status in ('retired','done') and all(
                        ordinal == index and owner_version == original + index
                        and isinstance(receipt,dict) and receipt.get('profile_version') == original + index + 1
                        for index,(ordinal,owner_version,receipt) in enumerate(items)))
                    if not confirmed:
                        baseline = None
                if baseline:
                    connection.execute('''INSERT INTO memory_profile_recovery_baselines
                      (window_id,origin_window_id,owner_version,dictionary_revision,config_revision)
                      VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                      (window,old,original+len(items),dictionary,config_revision))
                else:
                    connection.execute('''INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id)
                      VALUES (%s,%s) ON CONFLICT DO NOTHING''',(window,old))
            elif pristine_same_window:
                # No extraction job or inherited recovery state exists. New
                # extraction still checks each source's captured owner version.
                connection.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
        elif not pending:
            # There is no surviving manifest on which to hang reconciliation.
            # Fence uncertain owner writes even when every source was revoked;
            # a late delivery must not keep the old extractor pinned forever.
            connection.execute('''INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id)
              SELECT j.window_id,j.window_id FROM memory_profile_extraction_jobs j
              WHERE j.window_id=%s AND j.status='retired'
                AND EXISTS (SELECT FROM memory_profile_extraction_items i
                            WHERE i.window_id=j.window_id AND i.receipt IS NULL AND NOT i.fenced)
                AND NOT EXISTS (SELECT FROM memory_profile_recovery_pending p
                                WHERE p.origin_window_id=j.window_id)
              ON CONFLICT DO NOTHING''',(old,))
        connection.execute('''UPDATE memory_engine_window_recovery SET completed_at=CASE WHEN %s THEN NULL ELSE clock_timestamp() END,
          next_attempt=clock_timestamp()+interval '60 seconds' WHERE window_id=%s''',(pending,old))
        return True


def enqueue_window(connection, window_id):
    """Allocate an isolated bank and stable retain ID in the caller's transaction."""
    row = connection.execute('''INSERT INTO memory_engine_window_runs
      (window_id,snapshot_bank,retain_operation)
      SELECT window_id,%s,%s FROM memory_engine_windows WHERE window_id=%s
      ON CONFLICT(window_id) DO NOTHING RETURNING window_id''',
      ('snap-'+window_id.removeprefix('window-'),uuid4(),window_id)).fetchone()
    return bool(row)


def _release(connection, window_id, lease, status, delay=0):
    with connection.transaction():
        return bool(connection.execute('''UPDATE memory_engine_window_runs SET status=%s,
          lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp()+(%s * interval '1 second'),
          updated_at=clock_timestamp() WHERE window_id=%s AND lease_id=%s RETURNING window_id''',
          (status,delay,window_id,lease)).fetchone())


def _claim(connection):
    with connection.transaction():
        row = connection.execute('''SELECT r.window_id,r.status,r.snapshot_bank,r.retain_operation,a.config,w.app_id,
            r.consolidation_operation,r.summary_operation
          FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id)
          JOIN applications a ON a.app_id=w.app_id
          WHERE r.status IN ('ready','submitting','polling','retained','consolidation_submitting',
            'consolidation_polling','consolidated','summary_submitting','summary_polling','summarized','retiring','cleanup')
            AND r.next_attempt<=clock_timestamp() AND (r.lease_until IS NULL OR r.lease_until<clock_timestamp())
            AND (r.status<>'ready' OR
              (CASE WHEN NOT (a.config ? 'max_jobs') THEN 1
                    WHEN jsonb_typeof(a.config->'max_jobs')='number'
                      AND (a.config->>'max_jobs') ~ '^[0-9]{1,3}$' THEN (a.config->>'max_jobs')::integer
                    ELSE 0 END) >
              ((SELECT count(*) FROM memory_engine_jobs active WHERE active.app_id=a.app_id
                AND active.status IN ('submitting','polling','retiring')) +
               (SELECT count(*) FROM memory_engine_window_runs active JOIN memory_engine_windows aw USING(window_id)
                WHERE aw.app_id=a.app_id AND active.status IN
                  ('submitting','polling','consolidation_submitting','consolidation_polling',
                   'summary_submitting','summary_polling','retiring'))+
               (SELECT count(*) FROM memory_profile_extraction_jobs x JOIN memory_engine_windows ew USING(window_id)
                WHERE ew.app_id=a.app_id AND x.status='extracting')))
          ORDER BY r.next_attempt,r.created_at FOR UPDATE OF r,a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return None
        window,status,bank,operation,config,app,consolidation_operation,summary_operation = row
        if status in ('ready','retained','consolidated'):
            maximum = config.get('max_jobs',1)
            active = connection.execute('''SELECT
              (SELECT count(*) FROM memory_engine_jobs WHERE app_id=%s AND status IN ('submitting','polling','retiring'))+
              (SELECT count(*) FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id)
               WHERE w.app_id=%s AND r.status IN
                 ('submitting','polling','consolidation_submitting','consolidation_polling',
                  'summary_submitting','summary_polling','retiring'))+
              (SELECT count(*) FROM memory_profile_extraction_jobs x JOIN memory_engine_windows w USING(window_id)
               WHERE w.app_id=%s AND x.status='extracting')''',(app,app,app)).fetchone()[0]
            if status == 'ready' and (type(maximum) is not int or not 0 <= maximum <= 999 or active >= maximum):
                return None
        lease = uuid4()
        connection.execute('''UPDATE memory_engine_window_runs SET lease_id=%s,
          lease_until=clock_timestamp()+interval '5 minutes',attempts=attempts+1,
          updated_at=clock_timestamp() WHERE window_id=%s''',(lease,window))
        current = window_current(connection,window)
        if status == 'ready' and not current:
            connection.execute('''UPDATE memory_engine_window_runs SET status='skipped',lease_id=NULL,
              lease_until=NULL WHERE window_id=%s''',(window,))
            _queue_recovery(connection,window)
            return None
        if status == 'retained':
            if not current:
                return window,lease,'cleanup',bank,operation,None
            if type(maximum) is not int or not 0 <= maximum <= 999 or active >= maximum:
                connection.execute('''UPDATE memory_engine_window_runs SET lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '10 seconds' WHERE window_id=%s''',(window,))
                # This was useful work: the due item was deferred. Returning
                # None makes the outer worker sleep even when another tenant
                # has a runnable window immediately behind it.
                return window,lease,'deferred',bank,operation,None
            connection.execute("UPDATE memory_engine_window_runs SET status='consolidation_submitting' WHERE window_id=%s",
                               (window,))
            return window,lease,'start_consolidation',bank,operation,None
        if status == 'consolidated':
            if not current:
                return window,lease,'cleanup',bank,operation,None
            if type(maximum) is not int or not 0 <= maximum <= 999 or active >= maximum:
                connection.execute('''UPDATE memory_engine_window_runs SET lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '10 seconds' WHERE window_id=%s''',(window,))
                return window,lease,'deferred',bank,operation,None
            members = connection.execute('''SELECT j.job_id,j.document_id,r.event,s.source_kind
              FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              JOIN memory_event_sources s ON s.service_id=j.source_id
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,j.source_rev)
              WHERE m.window_id=%s ORDER BY j.job_id''',
              (window,)).fetchall()
            items = []
            for job,document,event,kind in members:
                state,text,_ = source_state(connection,job)
                if state != 'eligible':
                    raise ValueError('window changed under lock')
                meta = event['inline'] if kind == 'inline' else event['meta']
                items.append({'document_id':document,'content':text,'at':meta['at'],
                              'speaker':meta['speaker'],'role':meta.get('role')})
            connection.execute("UPDATE memory_engine_window_runs SET status='summary_submitting' WHERE window_id=%s",(window,))
            return window,lease,'start_summary',bank,operation,items
        if status == 'summarized':
            return window,lease,('summarized' if current else 'cleanup'),bank,operation,None
        if status in ('summary_submitting','summary_polling'):
            return window,lease,status,bank,operation,(summary_operation,current)
        if status in ('consolidation_submitting','consolidation_polling'):
            return window,lease,status,bank,operation,(consolidation_operation,current)
        if status == 'ready' or (status == 'submitting' and current):
            members = connection.execute('''SELECT j.job_id,j.document_id FROM memory_engine_window_members m
              JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s ORDER BY j.job_id''',
              (window,)).fetchall()
            items = []
            for job,document in members:
                state,text,_ = source_state(connection,job)
                if state != 'eligible':
                    raise ValueError('window changed under lock')
                items.append({'document_id':document,'content':text})
            if status == 'ready':
                connection.execute("UPDATE memory_engine_window_runs SET status='submitting' WHERE window_id=%s",
                                   (window,))
                return window,lease,'submit',bank,operation,items
            return window,lease,'submitting',bank,operation,items
        return window,lease,status,bank,operation,None


def run_window_once(connection, engine):
    """Perform one step, never holding database locks across an engine call."""
    if not connection.autocommit:
        raise ValueError('window worker requires an autocommit connection')
    claim = _claim(connection)
    if not claim:
        return False
    window,lease,action,bank,operation,items = claim
    try:
        if action == 'deferred':
            pass  # Quota and lease were already updated atomically in _claim.
        elif action == 'summarized':
            _release(connection,window,lease,'summarized',30)
        elif action == 'cleanup':
            # Even known outcomes need a durable fence: an engine-side retry
            # or delayed request must not recreate this bank after deletion.
            # Record intent before the network call so an unfinished or
            # unreachable engine holds the active quota even after a crash.
            with connection.transaction():
                marked = connection.execute('''UPDATE memory_engine_window_runs SET status='retiring'
                  WHERE window_id=%s AND lease_id=%s AND status=ANY(%s) RETURNING window_id''',
                  (window,lease,['cleanup','retained','consolidated','summarized'])).fetchone()
            if not marked:
                return True
            try:
                quiet = engine.retire_snapshot(bank)
            except Exception:
                quiet = False
            if not quiet:
                _release(connection,window,lease,'retiring',10)
            else:
                engine.delete_bank(bank)
                _finish_cleanup(connection,window,lease)
        elif action == 'retiring':
            _retire_unknown(connection,engine,window,lease,bank,'retiring')
        elif action == 'submit':
            engine.submit_snapshot(bank,operation,items)
            _release(connection,window,lease,'polling',1)
        elif action == 'start_consolidation':
            submitted = engine.submit_consolidation(bank)
            _consolidation_receipt(connection,window,lease,submitted)
        elif action == 'start_summary':
            submitted = engine.submit_summary(bank,items)
            _summary_receipt(connection,window,lease,submitted)
        elif action == 'summary_submitting':
            operations = engine.summary_operations(bank)
            if len(operations) == 1:
                _summary_receipt(connection,window,lease,operations[0][0])
            else:
                _retire_unknown(connection,engine,window,lease,bank,'summary_submitting')
        elif action == 'summary_polling':
            submitted,_ = items
            result = engine.operation(bank,submitted)
            if result in ('not_found','cancelled'):
                # The receipt may have expired or cancellation may still be
                # executing. Fence the bank before cleaning or retrying.
                _retire_unknown(connection,engine,window,lease,bank,'summary_polling')
            elif result in ('completed','failed'):
                operations = engine.summary_operations(bank)
                if any(status == 'cancelled' for _,status in operations):
                    _retire_unknown(connection,engine,window,lease,bank,'summary_polling')
                elif any(status not in ('completed','failed') for _,status in operations):
                    _release(connection,window,lease,'summary_polling',5)
                else:
                    # A completed model operation can still have produced an
                    # empty, stale or missing mental model. Never pin such a
                    # window as summarized: fence and retry it in a new bank.
                    # Transport failures propagate to the outer retry, keeping
                    # this same operation instead of generating it again.
                    summary_valid = False
                    if result == 'completed':
                        try:
                            engine.summary(bank)
                            summary_valid = True
                        except ValueError:
                            pass
                    with connection.transaction():
                        current = window_current(connection,window)
                        connection.execute('''UPDATE memory_engine_window_runs SET status=%s,retry_after_cleanup=%s,
                          retry_count=CASE WHEN %s THEN 0 ELSE retry_count END,
                          lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
                          WHERE window_id=%s AND lease_id=%s''',
                          ('summarized' if current and summary_valid else 'cleanup',
                           current and not summary_valid,current and summary_valid,window,lease))
            else:
                _release(connection,window,lease,'summary_polling',5)
        elif action == 'consolidation_submitting':
            operations = engine.consolidation_operations(bank)
            if len(operations) == 1:
                _consolidation_receipt(connection,window,lease,operations[0][0])
            else:
                _retire_unknown(connection,engine,window,lease,bank,'consolidation_submitting')
        elif action == 'consolidation_polling':
            submitted,_ = items
            result = engine.operation(bank,submitted)
            if result in ('not_found','cancelled'):
                # The receipt may have expired or cancellation may still be
                # executing. Fence the bank before cleaning or retrying.
                _retire_unknown(connection,engine,window,lease,bank,'consolidation_polling')
            elif result in ('completed','failed'):
                operations = engine.consolidation_operations(bank)
                if any(status == 'cancelled' for _,status in operations):
                    _retire_unknown(connection,engine,window,lease,bank,'consolidation_polling')
                elif any(status not in ('completed','failed') for _,status in operations):
                    _release(connection,window,lease,'consolidation_polling',5)
                else:
                    with connection.transaction():
                        current = window_current(connection,window)
                        connection.execute('''UPDATE memory_engine_window_runs SET status=%s,retry_after_cleanup=%s,lease_id=NULL,
                          lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
                          WHERE window_id=%s AND lease_id=%s''',
                          ('consolidated' if current and result == 'completed' else 'cleanup',
                           current and result != 'completed',window,lease))
            else:
                _release(connection,window,lease,'consolidation_polling',5)
        else:
            result = engine.operation(bank,operation)
            if result == 'completed':
                with connection.transaction():
                    current = window_current(connection,window)
                    connection.execute('''UPDATE memory_engine_window_runs SET status=%s,lease_id=NULL,
                      lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
                      WHERE window_id=%s AND lease_id=%s''',
                      ('retained' if current else 'cleanup',window,lease))
            elif result == 'failed':
                _failed_attempt(connection,window,lease)
            elif result == 'cancelled' or (result == 'not_found' and (action == 'polling' or items is None)):
                _retire_unknown(connection,engine,window,lease,bank,action)
            elif result == 'not_found' and action == 'submitting' and items is not None:
                engine.submit_snapshot(bank,operation,items)
                _release(connection,window,lease,'polling',1)
            else:
                # An unanswered submission may still arrive.  In particular,
                # never claim cleanup completed just because the operation was
                # not yet visible after an input was revoked.
                _release(connection,window,lease,'submitting' if action == 'submitting' else 'polling',5)
    except SubmissionNotSent:
        # Only a positively identified connection timeout permits replay of a
        # non-idempotent request. Unknown outcomes continue to be reconciled.
        retry = {'submit':'ready','start_consolidation':'retained','start_summary':'consolidated'}.get(action,action)
        _release(connection,window,lease,retry,10)
    except Exception:
        retry = {'submit':'submitting','start_consolidation':'consolidation_submitting',
                 'start_summary':'summary_submitting'}.get(action,action)
        # A retirement may already have committed before a later local failure.
        # Never undo that durable intent using the action captured before it.
        with connection.transaction():
            connection.execute('''UPDATE memory_engine_window_runs SET
              status=CASE WHEN status='retiring' THEN status ELSE %s END,
              lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp()+interval '10 seconds',
              updated_at=clock_timestamp() WHERE window_id=%s AND lease_id=%s''',
              (retry,window,lease))
    return True


def _retire_unknown(connection, engine, window, lease, bank, status):
    """Fence a lost submission, then retry the immutable window in a new bank.

    An older request may still be in transit. The fence and active-operation
    query run together in the engine database; while admitted work remains the
    window keeps its active quota. A missing fence is an error, never permission
    to delete. The lease protects the local transition if a worker was replaced.
    """
    with connection.transaction():
        marked = connection.execute('''UPDATE memory_engine_window_runs SET status='retiring'
          WHERE window_id=%s AND lease_id=%s AND status=%s RETURNING window_id''',
          (window,lease,status)).fetchone()
    if not marked:
        return
    try:
        if not engine.retire_snapshot(bank):
            _release(connection,window,lease,'retiring',10)
            return
    except Exception:
        _release(connection,window,lease,'retiring',10)
        return
    with connection.transaction():
        current = window_current(connection,window)
        connection.execute('''UPDATE memory_engine_window_runs SET status='cleanup',retry_after_cleanup=%s,
          lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
          WHERE window_id=%s AND lease_id=%s AND status='retiring' ''',(current,window,lease))


def _consolidation_receipt(connection, window, lease, operation):
    with connection.transaction():
        connection.execute('''UPDATE memory_engine_window_runs SET consolidation_operation=%s,
          status='consolidation_polling',lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp()+interval '1 second',updated_at=clock_timestamp()
          WHERE window_id=%s AND lease_id=%s''',(operation,window,lease))


def _summary_receipt(connection, window, lease, operation):
    with connection.transaction():
        connection.execute('''UPDATE memory_engine_window_runs SET summary_operation=%s,
          status='summary_polling',lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp()+interval '1 second',updated_at=clock_timestamp()
          WHERE window_id=%s AND lease_id=%s''',(operation,window,lease))


def _failed_attempt(connection, window, lease):
    with connection.transaction():
        current = window_current(connection,window)
        connection.execute('''UPDATE memory_engine_window_runs SET status='cleanup',retry_after_cleanup=%s,
          lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
          WHERE window_id=%s AND lease_id=%s''',(current,window,lease))


def _finish_cleanup(connection, window, lease):
    """Only the active cleanup lease may rotate to a fresh attempt."""
    with connection.transaction():
        row = connection.execute('''SELECT retry_after_cleanup FROM memory_engine_window_runs
          WHERE window_id=%s AND lease_id=%s FOR UPDATE''',(window,lease)).fetchone()
        if not row:
            return False
        if row[0] and window_current(connection,window):
            connection.execute('''UPDATE memory_engine_window_runs SET status='ready',
              snapshot_bank=%s,retain_operation=%s,consolidation_operation=NULL,summary_operation=NULL,retry_after_cleanup=false,
              retry_count=least(retry_count+1,7),
              lease_id=NULL,lease_until=NULL,
              next_attempt=clock_timestamp()+(least(600,10*(1 << least(retry_count,6))) * interval '1 second'),
              updated_at=clock_timestamp() WHERE window_id=%s AND lease_id=%s''',
              ('snap-'+window.removeprefix('window-')+'-'+uuid4().hex,uuid4(),window,lease))
        else:
            connection.execute('''UPDATE memory_engine_window_runs SET status='cleaned',retry_after_cleanup=false,
              lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
              WHERE window_id=%s AND lease_id=%s''',(window,lease))
            _queue_recovery(connection,window)
        return True
