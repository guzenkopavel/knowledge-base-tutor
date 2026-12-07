"""Conservative operator observation of a staged embedding index."""

from services.memory.embedding_worker import _config, _configs
from services.memory.engine_queue import source_state


def _count(connection, app_id, revision, config):
    models = _configs(config)
    if len(models) != 2:
        raise ValueError('a distinct valid staged model is required')
    active, staged = _config(config), models[1]
    result = {'config_revision':revision, 'active':{'model_revision':active[0], 'dimensions':active[1]},
              'staged':{'model_revision':staged[0], 'dimensions':staged[1]},
              'eligible':0, 'indexed':0, 'missing':0, 'unresolved':0, 'excluded':0}
    rows = connection.execute('''SELECT s.service_id,j.job_id,
      EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
      FROM memory_event_sources s LEFT JOIN memory_engine_jobs j
        ON j.source_id=s.service_id AND j.source_rev=s.current_rev
      WHERE s.app_id=%s AND s.revoked_at IS NULL ORDER BY s.service_id''',(app_id,)).fetchall()
    for source, job, redacted in rows:
        if redacted:
            result['excluded'] += 1
            continue
        if job is None:
            result['unresolved'] += 1
            continue
        state, _, _ = source_state(connection,job)
        if state == 'unsupported':
            result['excluded'] += 1
        elif state != 'eligible':
            result['unresolved'] += 1
        else:
            result['eligible'] += 1
            exists = connection.execute('''SELECT 1 FROM memory_source_embeddings
              WHERE job_id=%s AND model_revision=%s AND dimensions=%s''',(job,*staged)).fetchone()
            result['indexed' if exists else 'missing'] += 1
    result['complete_at_observation'] = not result['missing'] and not result['unresolved']
    return result


def coverage(connection, app_id):
    """Count current sources without disclosing their contents.

    This is an observation, not a cutover barrier: rights, writes and vectors
    can change after it commits. Sources without a registered job or without
    current authority count as unresolved rather than being called complete.
    """
    if not connection.autocommit:
        raise ValueError('coverage requires an autocommit connection')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        row = connection.execute('SELECT config_revision,config FROM applications WHERE app_id=%s FOR SHARE',
                                 (app_id,)).fetchone()
        if not row:
            raise ValueError('unknown application')
        return _count(connection,app_id,*row)


def main():
    import argparse
    import json
    import os
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    args = parser.parse_args()
    with psycopg.connect(os.environ.get('DATABASE_URL', ''),autocommit=True) as connection:
        print(json.dumps(coverage(connection,args.app_id),ensure_ascii=False))


if __name__ == '__main__':
    main()
