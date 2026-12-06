"""Install the engine-specific snapshot fence before starting its worker."""
import os
from pathlib import Path

import psycopg


def install(database_url, sql):
    if not database_url:
        raise ValueError('Hindsight fence database URL is required')
    with psycopg.connect(database_url, connect_timeout=5) as db:
        # Serialize concurrent installers; DDL and all trigger replacements
        # commit together, preserving existing durable retirement rows.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended('companion-hindsight-fence-install', 0))")
        db.execute(sql)
        for table, expected, primary in (
            ('companion_retired_banks', [('bank_id','NO','text'),
                                         ('retired_at','YES','timestamp with time zone')], ['bank_id']),
            ('companion_retired_documents', [('bank_id','NO','text'), ('document_id','NO','text'),
                                             ('retired_at','YES','timestamp with time zone')],
             ['bank_id','document_id']),
        ):
            columns = db.execute('''SELECT column_name,is_nullable,data_type FROM information_schema.columns
              WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position''',(table,)).fetchall()
            keys = db.execute('''SELECT array_agg(a.attname::text ORDER BY k.ordinality)
              FROM pg_catalog.pg_constraint c
              JOIN pg_catalog.pg_class t ON t.oid=c.conrelid
              JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
              JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(attnum,ordinality) ON true
              JOIN pg_catalog.pg_attribute a ON a.attrelid=t.oid AND a.attnum=k.attnum
              WHERE n.nspname='public' AND t.relname=%s AND c.contype='p' AND c.convalidated''',
              (table,)).fetchone()[0]
            if columns != expected or keys != primary:
                raise ValueError('incompatible Hindsight fence table')


def main():
    sql = (Path(__file__).resolve().parents[2] / 'deploy/hindsight/fence.sql').read_text()
    install(os.environ.get('HINDSIGHT_FENCE_DATABASE_URL'), sql)


if __name__ == '__main__':
    main()
