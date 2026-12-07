"""Read-only, per-application queue and cleanup observations for operators."""


def observe(connection, app_id):
    """Return aggregate counts and ages; no subjects, source IDs or text.

    Each observation is a single repeatable-read snapshot, not a guarantee of
    future availability. Completed cleanup durations describe the last cleanup
    retained per job; rows already cleaning at migration have unknown starts.
    """
    if not connection.autocommit:
        raise ValueError('observation requires an autocommit connection')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if not connection.execute('SELECT 1 FROM applications WHERE app_id=%s',(app_id,)).fetchone():
            raise ValueError('unknown application')
        rows=connection.execute('''WITH queue AS (
          SELECT 'retain' AS kind,j.status,j.created_at,j.cleanup_started_at,j.cleanup_completed_at
            FROM memory_engine_jobs j WHERE j.app_id=%s
          UNION ALL
          SELECT 'embedding',t.status,j.created_at,NULL::timestamptz,NULL::timestamptz
            FROM memory_embedding_tasks t JOIN memory_engine_jobs j USING(job_id) WHERE j.app_id=%s
          UNION ALL
          SELECT 'window',r.status,r.created_at,r.cleanup_started_at,r.cleanup_completed_at
            FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
          UNION ALL
          SELECT 'profile_extraction',x.status,x.created_at,NULL::timestamptz,NULL::timestamptz
            FROM memory_profile_extraction_jobs x JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
          UNION ALL
          SELECT 'profile_extraction_exclusion',e.reason,e.created_at,NULL::timestamptz,NULL::timestamptz
            FROM memory_profile_extraction_exclusions e JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
          UNION ALL
          SELECT 'profile_recovery',CASE WHEN p.reason IS NULL THEN p.status ELSE p.status || ':' || p.reason END,
            p.created_at,NULL::timestamptz,NULL::timestamptz
            FROM memory_profile_recovery_pending p JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
          UNION ALL
          SELECT 'profile_notice','pending',n.created_at,NULL::timestamptz,NULL::timestamptz
            FROM memory_profile_source_notices n WHERE n.app_id=%s AND n.delivered_at IS NULL
        )
        SELECT kind,status,count(*)::integer,
          greatest(0,extract(epoch FROM (clock_timestamp()-min(created_at))))::float8
          FROM queue GROUP BY kind,status ORDER BY kind,status''',(app_id,)*7).fetchall()
        cleanup=connection.execute('''WITH tracked AS (
          SELECT status,cleanup_started_at,cleanup_completed_at FROM memory_engine_jobs WHERE app_id=%s
          UNION ALL SELECT r.status,r.cleanup_started_at,r.cleanup_completed_at
            FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
        ) SELECT count(*) FILTER (WHERE status IN ('cleanup','retiring'))::integer,
          count(*) FILTER (WHERE status IN ('cleanup','retiring') AND cleanup_started_at IS NULL)::integer,
          CASE WHEN min(cleanup_started_at) FILTER (WHERE status IN ('cleanup','retiring')) IS NULL THEN NULL
            ELSE greatest(0,extract(epoch FROM (clock_timestamp()-min(cleanup_started_at)
              FILTER (WHERE status IN ('cleanup','retiring')))))::float8 END,
          count(*) FILTER (WHERE cleanup_completed_at IS NOT NULL)::integer,
          max(extract(epoch FROM cleanup_completed_at-cleanup_started_at))::float8
          FROM tracked''',(app_id,app_id)).fetchone()
        retries=connection.execute('''SELECT count(*)::integer,coalesce(max(r.retry_count),0)::integer,
          max(greatest(0,extract(epoch FROM (r.next_attempt-clock_timestamp()))))::float8
          FROM memory_engine_window_runs r JOIN memory_engine_windows w USING(window_id)
          WHERE w.app_id=%s AND r.status='ready' AND r.retry_count>0''',(app_id,)).fetchone()
        embeddings=connection.execute('''SELECT
          count(*) FILTER (WHERE t.status='ready' AND t.attempts>0)::integer,
          count(*) FILTER (WHERE t.status='ready' AND t.lease_until>clock_timestamp())::integer,
          coalesce(max(t.attempts) FILTER (WHERE t.status='ready'),0)::integer
          FROM memory_embedding_tasks t JOIN memory_engine_jobs j USING(job_id)
          WHERE j.app_id=%s''',(app_id,)).fetchone()
        return {'app_id':app_id,'queues':[{'kind':kind,'status':status,'count':count,
                    'oldest_age_seconds':age} for kind,status,count,age in rows],
                'window_retries':{'waiting':retries[0],'max_retry_count':retries[1],
                    'max_wait_seconds':retries[2]},
                'embedding_work':{'ready_attempted':embeddings[0], 'active_leases':embeddings[1],
                    'max_attempts':embeddings[2]},
                'cleanup':{'pending':cleanup[0],'pending_unknown_start':cleanup[1],
                    'oldest_pending_seconds':cleanup[2],'completed_samples':cleanup[3],
                    'max_last_duration_seconds':cleanup[4]}}


def main():
    import argparse
    import json
    import os
    import psycopg
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    args=parser.parse_args()
    with psycopg.connect(os.environ.get('DATABASE_URL',''),autocommit=True) as connection:
        print(json.dumps(observe(connection,args.app_id),ensure_ascii=False))


if __name__=='__main__':
    main()
