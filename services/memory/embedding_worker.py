"""Restartable per-model embedding jobs; external calls run without DB locks."""
import logging
from uuid import uuid4

from services.memory.engine_queue import register_outbox, source_state
from services.memory.vector_store import _vector, publish_vector


def _config(config):
    value=config.get('embeddings')
    if not isinstance(value,dict) or value.get('enabled') is not True:
        return None
    model,dimensions=value.get('model_revision'),value.get('dimensions')
    if not isinstance(model,str) or not 1<=len(model)<=200 or type(dimensions) is not int or not 1<=dimensions<=3072:
        return None
    return model,dimensions


def _configs(config):
    """Active search model plus an optional independently built successor."""
    active = _config(config)
    if active is None:
        return ()
    staged = config['embeddings'].get('staged')
    candidate = _config({'embeddings': dict(staged, enabled=True)}) if isinstance(staged, dict) else None
    return (active,) if candidate is None or candidate == active else (active, candidate)


def schedule(connection, limit=100):
    """Register missing active and staged work without consuming another queue."""
    with connection.transaction():
        rows=connection.execute('''SELECT j.job_id,m.value FROM memory_engine_jobs j
          JOIN applications a ON a.app_id=j.app_id
          CROSS JOIN LATERAL jsonb_array_elements(jsonb_build_array(a.config->'embeddings',
              a.config->'embeddings'->'staged')) WITH ORDINALITY AS m(value,priority)
          WHERE a.config->'embeddings'->'enabled'='true'::jsonb
            AND jsonb_typeof(a.config->'embeddings'->'model_revision')='string'
            AND length(a.config->'embeddings'->>'model_revision') BETWEEN 1 AND 200
            AND jsonb_typeof(a.config->'embeddings'->'dimensions')='number'
            AND CASE WHEN (a.config->'embeddings'->>'dimensions') ~ '^[0-9]{1,4}$'
              THEN (a.config->'embeddings'->>'dimensions')::integer BETWEEN 1 AND 3072 ELSE false END
            AND jsonb_typeof(m.value->'model_revision')='string'
            AND length(m.value->>'model_revision') BETWEEN 1 AND 200
            AND jsonb_typeof(m.value->'dimensions')='number'
            AND CASE WHEN (m.value->>'dimensions') ~ '^[0-9]{1,4}$'
              THEN (m.value->>'dimensions')::integer BETWEEN 1 AND 3072 ELSE false END
            AND NOT EXISTS (SELECT 1 FROM memory_embedding_tasks t WHERE t.job_id=j.job_id
              AND t.model_revision=m.value->>'model_revision'
              AND t.dimensions::text=m.value->>'dimensions')
          ORDER BY j.created_at,j.job_id,m.priority LIMIT %s''',(limit,)).fetchall()
        count=0
        for job,model_config in rows:
            selected=_config({'embeddings': dict(model_config, enabled=True)})
            if selected:
                inserted=connection.execute('''INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions)
                  VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING job_id''',(job,*selected)).fetchone()
                count+=bool(inserted)
        return count


def run_once(connection, provider):
    if not connection.autocommit:
        raise ValueError('embedding worker requires an autocommit connection')
    registered=register_outbox(connection)
    scheduled=schedule(connection)
    with connection.transaction():
        row=connection.execute('''SELECT t.job_id,t.model_revision,t.dimensions,a.config_revision,a.config
          FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id
          JOIN memory_event_sources s ON s.service_id=j.source_id
          JOIN applications a ON a.app_id=j.app_id
          WHERE t.status IN ('ready','retired') AND t.next_attempt<=clock_timestamp()
            AND (t.status='ready' OR (s.revoked_at IS NULL AND s.current_rev=j.source_rev))
            AND (t.lease_until IS NULL OR t.lease_until<clock_timestamp())
            AND a.config->'embeddings'->'enabled'='true'::jsonb
            AND ((t.model_revision=a.config->'embeddings'->>'model_revision'
                  AND t.dimensions::text=a.config->'embeddings'->>'dimensions')
              OR (t.model_revision=a.config->'embeddings'->'staged'->>'model_revision'
                  AND t.dimensions::text=a.config->'embeddings'->'staged'->>'dimensions'))
          -- Give fresh work a short head start over background rechecks,
          -- without starving a retired task indefinitely under load.
          ORDER BY t.next_attempt + CASE WHEN t.status='retired' THEN interval '30 seconds'
                                         ELSE interval '0 seconds' END,
                   j.created_at,t.job_id FOR UPDATE OF t SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return bool(registered or scheduled)
        job,model,dimensions,config_revision,config=row
        state,text,epoch,authority=source_state(connection,job,with_authority=True)
        if state != 'eligible':
            # A generated reply or delivery receipt cannot turn into user input.
            # Revisions have separate jobs. Missing grants and paused policies
            # can change, so those still need their normal retry.
            connection.execute('''UPDATE memory_embedding_tasks SET status=%s,
              next_attempt=CASE WHEN %s THEN 'infinity'::timestamptz ELSE clock_timestamp()+interval '30 seconds' END
              WHERE (job_id,model_revision,dimensions)=(%s,%s,%s)''',
              ('ready' if state=='paused' else 'retired',state=='unsupported',job,model,dimensions))
            return True
        lease=uuid4()
        connection.execute('''UPDATE memory_embedding_tasks SET lease_id=%s,lease_until=clock_timestamp()+interval '2 minutes',
          attempts=attempts+1 WHERE (job_id,model_revision,dimensions)=(%s,%s,%s)''',(lease,job,model,dimensions))
    stage='provider'
    try:
        vector=provider.embed(text,model,dimensions)
        _vector(vector)
        if len(vector)!=dimensions:
            raise ValueError('embedding dimension mismatch')
        stage='publication'
        with connection.transaction():
            current=connection.execute('''SELECT t.lease_id,a.config_revision,a.config,t.lease_until>clock_timestamp() FROM memory_embedding_tasks t
              JOIN memory_engine_jobs j ON j.job_id=t.job_id JOIN applications a ON a.app_id=j.app_id
              WHERE (t.job_id,t.model_revision,t.dimensions)=(%s,%s,%s) FOR UPDATE OF t FOR SHARE OF a''',
              (job,model,dimensions)).fetchone()
            if not current or current[0]!=lease or not current[3]:
                return True
            valid=current[1]==config_revision and (model,dimensions) in _configs(current[2])
            state,_,current_epoch,current_authority=source_state(connection,job,with_authority=True)
            changed_authority=(state=='eligible' and current_epoch==epoch and current_authority!=authority)
            published=valid and not changed_authority and publish_vector(
                connection,job,model,vector,epoch,expected_authority=authority)
            connection.execute('''UPDATE memory_embedding_tasks SET status=%s,lease_id=NULL,lease_until=NULL,
              next_attempt=CASE WHEN %s THEN clock_timestamp()+interval '30 seconds' ELSE next_attempt END
              WHERE (job_id,model_revision,dimensions)=(%s,%s,%s) AND lease_id=%s''',
              ('done' if published else 'ready' if not valid or changed_authority else 'retired',
               not published and valid and not changed_authority,job,model,dimensions,lease))
    except Exception as exc:
        # Exception messages may contain input, URLs or credentials. Keep the
        # failure diagnosable without putting them or the vector in the logs.
        logging.warning('Embedding task failed during %s (%s); retry scheduled',
                        stage, type(exc).__name__)
        with connection.transaction():
            connection.execute('''UPDATE memory_embedding_tasks SET lease_id=NULL,lease_until=NULL,
              next_attempt=clock_timestamp()+interval '30 seconds'
              WHERE (job_id,model_revision,dimensions)=(%s,%s,%s) AND lease_id=%s''',(job,model,dimensions,lease))
    return True


def main():
    import logging
    import os
    import signal
    import time
    import psycopg
    from services.common.migrate import verify_migrations
    from services.memory.embeddings import Embeddings

    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    stopped=False
    def stop(_signum,_frame):
        nonlocal stopped
        stopped=True
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    provider=Embeddings(os.environ['MEMORY_EMBEDDINGS_URL'],os.environ['MEMORY_EMBEDDINGS_KEY'])
    while not stopped:
        try:
            with psycopg.connect(os.environ.get('DATABASE_URL',''),autocommit=True) as connection:
                verify_migrations(connection,'memory')
                while not stopped:
                    if not run_once(connection,provider):
                        time.sleep(1)
        except (psycopg.Error,OSError,ValueError):
            logging.error('Embedding worker unavailable; retrying')
            if not stopped:
                time.sleep(5)


if __name__=='__main__':
    main()
