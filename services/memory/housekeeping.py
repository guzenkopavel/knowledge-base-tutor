"""Bounded cleanup of expired, non-authoritative Memory read metadata."""
import logging
import os
import signal
import time

from psycopg import sql


def cleanup_expired(connection, batch_size=256):
    """Delete expired snapshots, without blocking readers or touching live data."""
    if type(batch_size) is not int or not 1 <= batch_size <= 4096:
        raise ValueError('invalid cleanup batch size')
    total = 0
    with connection.transaction():
        for table, key in (('memory_context_packets', 'packet_id'),
                           ('memory_record_cursors', 'cursor_id'),
                           ('memory_changes_cursors', 'cursor_id')):
            statement = sql.SQL('''DELETE FROM {table} WHERE {key} IN (
                SELECT {key} FROM {table} WHERE expires_at <= clock_timestamp()
                ORDER BY expires_at,{key} FOR UPDATE SKIP LOCKED LIMIT %s)
                RETURNING {key}''').format(table=sql.Identifier(table),key=sql.Identifier(key))
            total += len(connection.execute(statement, (batch_size,)).fetchall())
    return total


def main():
    import psycopg
    from services.common.migrate import verify_migrations
    from services.memory.commit_clock import CommitTimeUnavailable, capture_pending

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        try:
            with psycopg.connect(os.environ.get('DATABASE_URL', ''), autocommit=True, connect_timeout=5) as connection:
                verify_migrations(connection, 'memory')
                while not stopping:
                    deleted = cleanup_expired(connection)
                    captured = capture_pending(connection)
                    if deleted < 256 and captured < 256:
                        break
        except (psycopg.Error, OSError, ValueError, CommitTimeUnavailable):
            logging.error('Memory metadata cleanup unavailable; retrying')
        for _ in range(60):
            if stopping:
                break
            time.sleep(1)


if __name__ == '__main__':
    main()
