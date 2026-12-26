"""Restartable retain/cleanup state machine; network calls never hold DB locks."""
from uuid import uuid4

from services.memory.engine_queue import _opaque, register_outbox, source_state
from services.memory.hindsight import SubmissionNotSent


def _schedule(connection, job, lease, status, delay=0):
    with connection.transaction():
        updated = connection.execute('''UPDATE memory_engine_jobs SET status=%s,lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp()+(%s * interval '1 second'),updated_at=clock_timestamp()
          WHERE job_id=%s AND lease_id=%s RETURNING job_id''', (status,delay,job,lease)).fetchone()
        return bool(updated)


def _claim(connection):
    with connection.transaction():
        row = connection.execute('''SELECT j.job_id,j.status,j.bank_id,j.document_id,j.policy_epoch,j.operation_id,
          j.scope_grant_generation,j.speaker_grant_generation
          FROM memory_engine_jobs j JOIN applications a ON a.app_id=j.app_id
          WHERE j.status IN ('ready','submitting','polling','retiring','cleanup','published','cleaned','skipped')
            AND j.next_attempt<=statement_timestamp() AND (j.lease_until IS NULL OR j.lease_until<clock_timestamp())
            AND (j.status<>'ready' OR
              (CASE WHEN NOT (a.config ? 'max_jobs') THEN 1
                    WHEN jsonb_typeof(a.config->'max_jobs')='number'
                      AND (a.config->>'max_jobs') ~ '^[0-9]{1,3}$' THEN (a.config->>'max_jobs')::integer
                    ELSE 0 END) >
              (SELECT count(*) FROM memory_engine_jobs active WHERE active.app_id=j.app_id
                AND active.status IN ('submitting','polling','retiring')) +
              (SELECT count(*) FROM memory_engine_window_runs active JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=j.app_id AND active.status IN
                  ('submitting','polling','consolidation_submitting','consolidation_polling',
                   'summary_submitting','summary_polling','retiring')) +
              (SELECT count(*) FROM memory_profile_extraction_jobs x JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=j.app_id AND x.status='extracting'))
          ORDER BY j.next_attempt,j.created_at
          FOR UPDATE OF j,a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return None
        job,status,bank,document,epoch,operation,scope_generation,speaker_generation = row
        if status == 'ready':
            # Re-evaluate after acquiring the application row lock: a concurrent
            # claimant may have committed after the selection snapshot began.
            config,active = connection.execute('''SELECT a.config,
              (SELECT count(*) FROM memory_engine_jobs x WHERE x.app_id=a.app_id
                AND x.status IN ('submitting','polling','retiring'))+
              (SELECT count(*) FROM memory_engine_window_runs x JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=a.app_id AND x.status IN
                  ('submitting','polling','consolidation_submitting','consolidation_polling',
                   'summary_submitting','summary_polling','retiring'))+
              (SELECT count(*) FROM memory_profile_extraction_jobs x JOIN memory_engine_windows w USING(window_id)
                WHERE w.app_id=a.app_id AND x.status='extracting')
              FROM applications a JOIN memory_engine_jobs j ON j.app_id=a.app_id WHERE j.job_id=%s''',
              (job,)).fetchone()
            maximum = config.get('max_jobs', 1)
            if type(maximum) is not int or not 0 <= maximum <= 999 or active >= maximum:
                return None
        lease = uuid4()
        connection.execute('''UPDATE memory_engine_jobs SET lease_id=%s,lease_until=clock_timestamp()+interval '5 minutes',
          attempts=attempts+1,updated_at=clock_timestamp() WHERE job_id=%s''', (lease,job))
        state,text,current_epoch,authority = source_state(connection,job,with_authority=True)
        if status in ('cleaned','skipped'):
            # The old operation and document have already been fenced and
            # deleted (or the job was skipped before it could be sent).
            # A new authorization needs new external identities; never reuse
            # a tombstoned document or operation.
            if (state == 'eligible' and (status == 'skipped' or epoch != current_epoch or
                    scope_generation is None or speaker_generation is None or
                    authority != (scope_generation,speaker_generation))):
                new_operation=uuid4()
                new_document=_opaque('doc-', [bank,str(job),str(new_operation)])
                connection.execute('''UPDATE memory_engine_jobs SET status='ready',operation_id=%s,document_id=%s,
                  policy_epoch=NULL,scope_grant_generation=NULL,speaker_grant_generation=NULL,
                  lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp(),updated_at=clock_timestamp()
                  WHERE job_id=%s AND lease_id=%s''',(new_operation,new_document,job,lease))
                return job,lease,'rearmed',bank,new_document,None,None,new_operation,None
            else:
                connection.execute('''UPDATE memory_engine_jobs SET lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '5 minutes' WHERE job_id=%s AND lease_id=%s''',(job,lease))
            return job,lease,'deferred',bank,document,epoch,None,operation,None
        if status == 'ready':
            if state == 'paused':
                connection.execute('''UPDATE memory_engine_jobs SET lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '30 seconds' WHERE job_id=%s''',(job,))
                return job,lease,'deferred',bank,document,epoch,None,operation,None
            if state != 'eligible':
                connection.execute('''UPDATE memory_engine_jobs SET status='skipped',lease_id=NULL,lease_until=NULL,
                  next_attempt=clock_timestamp()+interval '5 minutes'
                  WHERE job_id=%s''',(job,))
                return job,lease,'deferred',bank,document,epoch,None,operation,None
            connection.execute('''UPDATE memory_engine_jobs SET status='submitting',policy_epoch=%s,
              scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
              (current_epoch,*authority,job))
            return job,lease,'submit',bank,document,current_epoch,text,operation,authority
        if status == 'published':
            stale = (scope_generation is None or speaker_generation is None or
                     state in ('retired','unsupported') or
                     state == 'eligible' and (current_epoch != epoch or authority != (scope_generation,speaker_generation)))
            action = 'cleanup' if stale else 'published'
            return job,lease,action,bank,document,epoch,None,operation,(scope_generation,speaker_generation)
        return job,lease,status,bank,document,epoch,None,operation,(scope_generation,speaker_generation)


class OutboxPoll:
    """Avoid rescanning the whole outbox for every due maintenance job."""

    def __init__(self):
        self.next_read = 0.0

    def poll(self, connection, now):
        if now >= self.next_read:
            count = register_outbox(connection, limit=100)
            self.next_read = now if count == 100 else now + 0.2


def run_once(connection, engine, *, poll=None):
    """Do one bounded step; cleanup is acknowledged only by the current lease."""
    if not connection.autocommit:
        raise ValueError('engine worker requires an autocommit connection')
    if poll is None:
        register_outbox(connection)
    else:
        import time
        poll.poll(connection, time.monotonic())
    claim = _claim(connection)
    if not claim:
        return False
    job,lease,action,bank,document,epoch,text,operation,authority = claim
    try:
        if action in ('rearmed','deferred'):
            # Local changes already committed; keep draining other ready work
            # without issuing an engine call or sleeping between backlog items.
            return True
        if action == 'published':
            _schedule(connection,job,lease,'published',30)
        elif action in ('cleanup','retiring'):
            _retire_document(connection,engine,job,lease,bank,document,action,operation)
        elif action == 'submit':
            engine.submit(bank,document,operation,text)
            _schedule(connection,job,lease,'polling',1)
        else:
            status = engine.operation(bank,operation)
            if status == 'completed':
                with connection.transaction():
                    state,_,current_epoch,current_authority = source_state(connection,job,with_authority=True)
                    valid = (state == 'eligible' and current_epoch == epoch and
                             None not in authority and current_authority == authority)
                    connection.execute('''UPDATE memory_engine_jobs SET status=%s,lease_id=NULL,lease_until=NULL,
                      next_attempt=clock_timestamp(),updated_at=clock_timestamp() WHERE job_id=%s AND lease_id=%s''',
                      ('published' if valid else 'cleanup',job,lease))
            elif status in ('failed','cancelled'):
                _schedule(connection,job,lease,'cleanup')
            elif status == 'not_found' and action in ('submitting','polling'):
                # An interrupted POST has an unknown outcome. Retry the same operation
                # only while the original source and policy are still eligible.
                # This also repairs a receipt pruned after polling began: the
                # same operation and document identifiers are reused.
                with connection.transaction():
                    state,text,current_epoch,current_authority = source_state(connection,job,with_authority=True)
                if state == 'eligible' and current_epoch == epoch and None not in authority and current_authority == authority:
                    engine.submit(bank,document,operation,text)
                    _schedule(connection,job,lease,'polling',1)
                elif state in ('retired','unsupported') or (state == 'eligible' and
                        (current_epoch != epoch or None in authority or current_authority != authority)):
                    _retire_document(connection,engine,job,lease,bank,document,action,operation)
                else:
                    _schedule(connection,job,lease,action,30)
            else:
                _schedule(connection,job,lease,'polling',5)
    except SubmissionNotSent:
        # Only the first attempt can prove that no prior request is in flight.
        # A later retry may fail to connect while an earlier POST is still
        # arriving, so it must retain the unknown-outcome barrier.
        _schedule(connection,job,lease,'ready' if action == 'submit' else action,10)
    except Exception:
        # Never log upstream bodies: they may contain user information.
        with connection.transaction():
            connection.execute('''UPDATE memory_engine_jobs SET
              status=CASE WHEN status='retiring' THEN status ELSE %s END,lease_id=NULL,lease_until=NULL,
              next_attempt=clock_timestamp()+interval '10 seconds',updated_at=clock_timestamp()
              WHERE job_id=%s AND lease_id=%s''',('submitting' if action == 'submit' else action,job,lease))
    return True


def _retire_document(connection, engine, job, lease, bank, document, status, operation):
    """Persist intent before fencing; only the lease holder acknowledges deletion."""
    with connection.transaction():
        marked = connection.execute('''UPDATE memory_engine_jobs SET status='retiring'
          WHERE job_id=%s AND lease_id=%s AND status=ANY(%s) RETURNING job_id''',
          (job,lease,['cleanup','published'] if status == 'cleanup' else [status])).fetchone()
    if not marked:
        return
    if not engine.retire_document(bank,document,operation):
        _schedule(connection,job,lease,'retiring',10)
        return
    engine.delete(bank,document)
    _schedule(connection,job,lease,'cleaned')


def main():
    import logging
    import os
    import signal
    import time

    import psycopg
    from services.common.migrate import verify_migrations
    from services.memory.hindsight import Hindsight
    from services.memory.engine_wakeup import Listener, enabled
    from services.memory.engine_window_worker import run_window_once, schedule_window, recover_window

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False
    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    engine = Hindsight(os.environ['HINDSIGHT_API_URL'])
    listener = Listener(os.environ.get('DATABASE_URL', '')) if enabled() else None
    while not stopping:
        try:
            with psycopg.connect(os.environ.get('DATABASE_URL', ''), autocommit=True) as connection:
                verify_migrations(connection, 'memory')
                poll = OutboxPoll()
                next_window_check = 0.0
                while not stopping:
                    retain_work = run_once(connection, engine, poll=poll)
                    now = time.monotonic()
                    if now >= next_window_check or not retain_work:
                        recovered = recover_window(connection)
                        scheduled = schedule_window(connection)
                        window_work = run_window_once(connection, engine)
                        if recovered or scheduled or window_work:
                            next_window_check = 0.0
                        else:
                            next_window_check = now + 0.2
                            if not retain_work:
                                if listener is None:
                                    time.sleep(1)
                                elif listener.wait(1):
                                    poll.next_read = 0.0
                                    next_window_check = 0.0
        except (psycopg.Error, OSError, ValueError):
            if listener is not None:
                listener.close()
            # No exception text or request/response body in worker logs.
            logging.error('Memory engine worker unavailable; retrying')
            if not stopping:
                time.sleep(5)

    if listener is not None:
        listener.close()


if __name__ == '__main__':
    main()
