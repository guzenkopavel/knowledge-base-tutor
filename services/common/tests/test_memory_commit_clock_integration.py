from datetime import timezone
import os
import unittest

from services.common.migrate import migrate
from services.memory.commit_clock import CommitTimeUnavailable, capture_pending, stage_transaction


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class CommitClockIntegrationTest(unittest.TestCase):
    def test_tuple_xmin_changes_on_update(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            db.execute('CREATE TEMP TABLE legacy_xmin_probe(value integer)')
            db.commit()
            inserted = db.execute('INSERT INTO legacy_xmin_probe VALUES (1) RETURNING xmin::text').fetchone()[0]
            db.commit()
            updated = db.execute('UPDATE legacy_xmin_probe SET value=2 RETURNING xmin::text').fetchone()[0]
            db.commit()
            self.assertNotEqual(inserted, updated)
            self.assertIsNotNone(db.execute('SELECT pg_xact_commit_timestamp(%s::xid)', (inserted,)).fetchone()[0])
            self.assertIsNotNone(db.execute('SELECT pg_xact_commit_timestamp(%s::xid)', (updated,)).fetchone()[0])

    def test_unresolvable_transaction_does_not_starve_later_capture(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as recovery:
            migrate(recovery, 'memory')
            capture_pending(recovery, limit=4096)
        with psycopg.connect(dsn) as aborted_writer:
            missing = stage_transaction(aborted_writer)
            aborted_writer.rollback()
        with psycopg.connect(dsn) as fixture:
            fixture.execute('INSERT INTO memory_commit_ledger(transaction_id) VALUES (%s::xid8)', (missing,))
        with psycopg.connect(dsn) as writer:
            good = stage_transaction(writer)
        with psycopg.connect(dsn) as recovery:
            self.assertEqual(capture_pending(recovery, limit=1), 1)
            state = recovery.execute('SELECT committed_at,capture_error FROM memory_commit_ledger '
                                     'WHERE transaction_id=%s::xid8', (missing,)).fetchone()
            self.assertIsNone(state[0])
            self.assertIsNotNone(state[1])
            self.assertEqual(capture_pending(recovery, limit=1), 1)
            self.assertIsNotNone(recovery.execute('SELECT committed_at FROM memory_commit_ledger '
                                                 'WHERE transaction_id=%s::xid8', (good,)).fetchone()[0])
            self.assertEqual(capture_pending(recovery, limit=1), 0)
            with self.assertRaises(CommitTimeUnavailable):
                capture_pending(recovery, transaction_id=missing)
        with psycopg.connect(dsn) as reader:
            with self.assertRaises(psycopg.Error):
                reader.execute('SELECT memory_knowledge_time(%s::xid8)', (missing,))
            reader.rollback()
        with psycopg.connect(dsn) as writer:
            recoverable = stage_transaction(writer)
        with psycopg.connect(dsn) as fixture:
            fixture.execute("UPDATE memory_commit_ledger SET capture_error='prior error' WHERE transaction_id=%s::xid8",
                            (recoverable,))
        with psycopg.connect(dsn) as recovery:
            self.assertEqual(capture_pending(recovery, transaction_id=recoverable), 1)
            committed, error = recovery.execute('SELECT committed_at,capture_error FROM memory_commit_ledger '
                'WHERE transaction_id=%s::xid8', (recoverable,)).fetchone()
            self.assertIsNotNone(committed)
            self.assertIsNone(error)

    def test_committed_timestamp_survives_process_loss_and_rollback_is_absent(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
        writer = psycopg.connect(dsn)
        try:
            transaction_id = stage_transaction(writer)
            self.assertEqual(stage_transaction(writer), transaction_id)
            with psycopg.connect(dsn) as observer:
                cutoff = observer.execute('SELECT clock_timestamp()').fetchone()[0]
                self.assertIsNone(observer.execute('SELECT 1 FROM memory_commit_ledger WHERE transaction_id=%s::xid8',
                                                   (transaction_id,)).fetchone())
            writer.commit()
        finally:
            writer.close()
        # Simulate loss of the writer before it could publish the commit time.
        with psycopg.connect(dsn) as recovery:
            self.assertGreater(recovery.execute('SELECT memory_knowledge_time(%s::xid8)',
                                                (transaction_id,)).fetchone()[0], cutoff)
            self.assertEqual(capture_pending(recovery, transaction_id=transaction_id), 1)
            recorded = recovery.execute('SELECT committed_at FROM memory_commit_ledger WHERE transaction_id=%s::xid8',
                                        (transaction_id,)).fetchone()[0]
            self.assertGreater(recorded.astimezone(timezone.utc),cutoff.astimezone(timezone.utc))
            self.assertEqual(capture_pending(recovery, transaction_id=transaction_id), 0)
        with psycopg.connect(dsn) as rollback:
            aborted = stage_transaction(rollback)
            rollback.rollback()
        with psycopg.connect(dsn, autocommit=True) as maintenance:
            maintenance.execute('VACUUM FREEZE memory_commit_ledger')
        with psycopg.connect(dsn) as reader:
            self.assertIsNone(reader.execute('SELECT 1 FROM memory_commit_ledger WHERE transaction_id=%s::xid8',
                                             (aborted,)).fetchone())
            self.assertEqual(reader.execute('SELECT committed_at FROM memory_commit_ledger WHERE transaction_id=%s::xid8',
                                            (transaction_id,)).fetchone()[0], recorded)
            self.assertEqual(reader.execute('SELECT memory_knowledge_time(%s::xid8)',
                                            (transaction_id,)).fetchone()[0], recorded)

    def test_unknown_publication_time_fails_closed(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            db.commit()
            with self.assertRaises(psycopg.Error):
                db.execute('SELECT memory_knowledge_time(NULL::xid8)')
            db.rollback()
            absent = db.execute('SELECT pg_current_xact_id()::text').fetchone()[0]
            with self.assertRaises(psycopg.Error):
                db.execute('SELECT memory_knowledge_time(%s::xid8)', (absent,))
            db.rollback()

    def test_uncommitted_current_transaction_cannot_be_resolved(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            staged = stage_transaction(db)
            with self.assertRaises(CommitTimeUnavailable):
                capture_pending(db, transaction_id=staged)
            db.rollback()

    def test_invalid_future_transaction_is_not_mistaken_for_commit(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            current = int(db.execute('SELECT pg_current_xact_id()::text').fetchone()[0])
            db.execute('INSERT INTO memory_commit_ledger(transaction_id) VALUES (%s::xid8)', (str(current + 1),))
            with self.assertRaises(CommitTimeUnavailable):
                capture_pending(db, transaction_id=str(current + 1))
            db.rollback()

    def test_recovery_accepts_writer_that_started_later(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as recovery:
            migrate(recovery, 'memory')
            current = int(recovery.execute('SELECT pg_current_xact_id()::text').fetchone()[0])
            with psycopg.connect(dsn) as writer:
                later = stage_transaction(writer)
                self.assertGreater(int(later),current)
            self.assertEqual(capture_pending(recovery, transaction_id=later),1)
