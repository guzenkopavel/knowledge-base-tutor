"""Read-only deployment audit for revisions with unknown publication times."""
import json
import os
import sys


def unknown_counts(connection):
    event, record, checkpoint = connection.execute('''SELECT
        (SELECT count(*) FROM memory_event_revisions WHERE commit_transaction IS NULL),
        (SELECT count(*) FROM memory_record_revisions WHERE commit_transaction IS NULL),
        (SELECT count(*) FROM memory_checkpoints WHERE commit_transaction IS NULL)''').fetchone()
    return {'event_revisions': event, 'record_revisions': record, 'checkpoints': checkpoint}


def main():
    import psycopg
    from services.common.migrate import verify_migrations

    with psycopg.connect(os.environ.get('DATABASE_URL', ''), connect_timeout=5) as connection:
        verify_migrations(connection, 'memory')
        counts = unknown_counts(connection)
    print(json.dumps({'unknown_publication_times': counts}))
    return 2 if any(counts.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
