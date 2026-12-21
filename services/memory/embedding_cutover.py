"""Promote a fully built staged model for one application."""
import json
import math

from services.memory.embedding_coverage import _count


class IncompleteCoverage(Exception):
    def __init__(self, report):
        self.report = report
        super().__init__('staged embedding coverage is incomplete')


def promote(connection, app_id, expected_revision):
    if not connection.autocommit or type(expected_revision) is not int or expected_revision < 1:
        raise ValueError('autocommit connection and expected config revision required')
    with connection.transaction():
        # READ COMMITTED is essential after waiting for existing app writers:
        # the subsequent scan must see their commits, not a pre-wait snapshot.
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        row=connection.execute('SELECT config_revision,config FROM applications WHERE app_id=%s FOR UPDATE',
                               (app_id,)).fetchone()
        if not row or row[0] != expected_revision or row[0] >= 2147483647:
            raise ValueError('configuration revision conflict')
        revision,config=row
        report=_count(connection,app_id,revision,config)
        if not report['complete_at_observation']:
            raise IncompleteCoverage(report)
        embeddings=dict(config['embeddings'])
        staged=dict(embeddings.pop('staged'))
        prefix = staged.get('dated_query_prefix', '')
        if not isinstance(prefix, str) or len(prefix) > 80:
            raise ValueError('invalid staged query prefix')
        for key in ('dated_min_similarity', 'max_similarity_gap'):
            if key in staged and (type(staged[key]) not in (int, float) or not 0 <= staged[key] <= 1):
                raise ValueError('invalid staged similarity setting')
        threshold=staged.get('min_similarity',0.3)
        if (isinstance(threshold,bool) or not isinstance(threshold,(int,float))
                or not math.isfinite(threshold) or not 0<=threshold<=1):
            raise ValueError('invalid staged similarity threshold')
        settings = ('model_revision', 'dimensions', 'min_similarity', 'dated_min_similarity', 'dated_query_prefix', 'max_similarity_gap')
        old={key:embeddings[key] for key in settings if key in embeddings}
        for key in settings:
            embeddings.pop(key,None)
            if key in staged:
                embeddings[key]=staged[key]
        embeddings['staged']=old
        updated=dict(config,embeddings=embeddings)
        binding=connection.execute('''UPDATE memory_embedding_active_binding SET model_revision=%s,dimensions=%s
          WHERE app_id=%s AND model_revision=%s AND dimensions=%s RETURNING app_id''',
          (report['staged']['model_revision'],report['staged']['dimensions'],app_id,
           report['active']['model_revision'],report['active']['dimensions'])).fetchone()
        if not binding:
            raise ValueError('active embedding binding conflict')
        connection.execute('UPDATE applications SET config_revision=%s,config=%s::jsonb WHERE app_id=%s',
                           (revision+1,json.dumps(updated,allow_nan=False),app_id))
        return {'config_revision':revision+1,'previous':report['active'],'active':report['staged'],
                'eligible':report['eligible'],'indexed':report['indexed']}


def main():
    import argparse
    import os
    import psycopg
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    parser.add_argument('expected_revision',type=int)
    args=parser.parse_args()
    with psycopg.connect(os.environ.get('DATABASE_URL', ''),autocommit=True) as connection:
        try:
            print(json.dumps(promote(connection,args.app_id,args.expected_revision),ensure_ascii=False))
        except IncompleteCoverage as exc:
            print(json.dumps(exc.report,ensure_ascii=False))
            raise SystemExit(2) from None


if __name__=='__main__':
    main()
