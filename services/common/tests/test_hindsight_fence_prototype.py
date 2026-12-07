"""Check the proposed database fence, without claiming Hindsight integration."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from threading import Event
import unittest


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class HindsightFencePrototypeTest(unittest.TestCase):
    def test_admission_retirement_and_late_requests(self):
        import psycopg
        dsn = ('postgresql://companion_hindsight:test-hindsight@127.0.0.1:'
               + os.environ['TEST_PG_PORT'] + '/companion_hindsight')
        sql = (Path(__file__).resolve().parents[3] / 'deploy/hindsight/fence.sql').read_text()
        with psycopg.connect(dsn, autocommit=True) as db:
            # Minimal tables isolate the lock protocol; they do not substitute
            # for exercising actual Hindsight tasks and its worker lifecycle.
            for table in ('banks', 'mental_models', 'async_operations'):
                db.execute(f'CREATE TABLE public.{table} (bank_id text NOT NULL, status text DEFAULT \'pending\')')
            db.execute("ALTER TABLE public.async_operations ADD COLUMN operation_id uuid DEFAULT gen_random_uuid(), ADD COLUMN operation_type text, ADD COLUMN result_metadata jsonb")
            db.execute(sql)
            db.execute(sql)  # Installing twice must preserve the fence.
            from services.memory.install_hindsight_fence import install
            install(dsn, sql)
            # CREATE TABLE IF NOT EXISTS must not silently accept an old or
            # damaged registry with the same column names but different keys.
            db.execute('ALTER TABLE public.companion_retired_documents DROP CONSTRAINT companion_retired_documents_pkey')
            with self.assertRaises(ValueError):
                install(dsn, sql)
            db.execute('ALTER TABLE public.companion_retired_documents ADD PRIMARY KEY (bank_id,document_id)')
            db.execute('ALTER TABLE public.companion_retired_banks ALTER COLUMN retired_at TYPE timestamp')
            with self.assertRaises(ValueError):
                install(dsn, sql)
            db.execute('ALTER TABLE public.companion_retired_banks ALTER COLUMN retired_at TYPE timestamptz USING retired_at AT TIME ZONE \'UTC\'')
            install(dsn, sql)
            db.execute("INSERT INTO public.banks (bank_id) VALUES ('a'), ('b')")
            # The private guard is confined to Memory-managed banks.
            db.execute("INSERT INTO public.async_operations (bank_id,status) VALUES ('unmanaged','processing')")
            db.execute("UPDATE public.async_operations SET status='cancelled' WHERE bank_id='unmanaged'")
            db.execute("DELETE FROM public.async_operations WHERE bank_id='unmanaged'")

        admitted = Event()
        release = Event()
        retirement_started = Event()
        retired = Event()
        def submit_before_fence():
            with psycopg.connect(dsn) as connection:
                connection.execute("INSERT INTO public.async_operations (bank_id) VALUES ('a')")
                admitted.set()
                if not release.wait(5):
                    raise TimeoutError('test admission not released')
        def retire():
            if not admitted.wait(5):
                raise TimeoutError('test admission did not start')
            with psycopg.connect(dsn) as connection:
                retirement_started.set()
                connection.execute("SELECT public.companion_retire_bank('a')")
            retired.set()
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = executor.submit(submit_before_fence)
            retiring = executor.submit(retire)
            self.assertTrue(retirement_started.wait(5))
            self.assertFalse(retired.wait(.2))
            release.set()
            pending.result(timeout=5)
            retiring.result(timeout=5)
        with psycopg.connect(dsn, autocommit=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM public.async_operations WHERE bank_id='a'").fetchone()[0], 1)
            for table in ('banks', 'mental_models', 'async_operations'):
                with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                    db.execute(f"INSERT INTO public.{table} (bank_id) VALUES ('a')")
                db.execute(f"INSERT INTO public.{table} (bank_id) VALUES ('b')")
            db.execute("DELETE FROM public.banks WHERE bank_id='a'")
            # A late bank-creating request stays fenced after deletion and
            # reinstall; replaying retirement itself is idempotent.
            db.execute(sql)
            db.execute("SELECT public.companion_retire_bank('a')")
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("INSERT INTO public.banks (bank_id) VALUES ('a')")
            db.execute('ALTER TABLE public.mental_models DISABLE TRIGGER companion_guard_model')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("SELECT public.companion_retire_bank('incomplete')")
            self.assertEqual(db.execute("SELECT count(*) FROM public.companion_retired_banks WHERE bank_id='incomplete'").fetchone()[0], 0)
            db.execute(sql)
            db.execute("SELECT public.companion_retire_bank('incomplete')")
        # A transaction may have acquired a snapshot before retirement. It
        # must not use that older snapshot to admit work after the barrier.
        with psycopg.connect(dsn) as stale, psycopg.connect(dsn, autocommit=True) as retiring:
            stale.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            stale.execute('SELECT count(*) FROM public.companion_retired_banks').fetchone()
            retiring.execute("SELECT public.companion_retire_bank('stale')")
            with self.assertRaises((psycopg.errors.ObjectNotInPrerequisiteState,
                                    psycopg.errors.SerializationFailure)):
                stale.execute("INSERT INTO public.banks (bank_id) VALUES ('stale')")

        from services.memory.hindsight_fence import retire_snapshot
        with self.assertRaises(ValueError):
            retire_snapshot(dsn, 'a')  # Never retire a shared source bank.
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("INSERT INTO public.banks (bank_id) VALUES ('snap-test')")
            db.execute("INSERT INTO public.async_operations (bank_id,status) VALUES ('snap-test','processing')")
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("INSERT INTO public.async_operations (bank_id,status) VALUES ('snap-cancel','processing')")
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("UPDATE public.async_operations SET status='cancelled' WHERE bank_id='snap-cancel'")
            db.execute('ALTER TABLE public.async_operations DISABLE TRIGGER companion_guard_cancel')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                retire_snapshot(dsn, 'snap-cancel')
            # A cancellation predating installation may still be running.
            db.execute("UPDATE public.async_operations SET status='cancelled' WHERE bank_id='snap-cancel'")
            db.execute('ALTER TABLE public.async_operations ENABLE TRIGGER companion_guard_cancel')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("UPDATE public.async_operations SET status='pending' WHERE bank_id='snap-cancel'")
            db.execute('ALTER TABLE public.async_operations DISABLE TRIGGER companion_guard_cancel_requeue')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                retire_snapshot(dsn, 'snap-cancel')
            db.execute('ALTER TABLE public.async_operations ENABLE TRIGGER companion_guard_cancel_requeue')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("DELETE FROM public.async_operations WHERE bank_id='snap-cancel'")
            db.execute('ALTER TABLE public.async_operations DISABLE TRIGGER companion_guard_operation_delete')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                retire_snapshot(dsn, 'snap-cancel')
            db.execute('ALTER TABLE public.async_operations ENABLE TRIGGER companion_guard_operation_delete')
        self.assertFalse(retire_snapshot(dsn, 'snap-cancel'))
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("UPDATE public.async_operations SET status='failed' WHERE bank_id='snap-cancel'")
        self.assertTrue(retire_snapshot(dsn, 'snap-cancel'))
        self.assertFalse(retire_snapshot(dsn, 'snap-test'))
        with psycopg.connect(dsn, autocommit=True) as db:
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("INSERT INTO public.async_operations (bank_id) VALUES ('snap-test')")
            db.execute("UPDATE public.async_operations SET status='completed' WHERE bank_id='snap-test'")
        self.assertTrue(retire_snapshot(dsn, 'snap-test'))
        self.assertTrue(retire_snapshot(dsn, 'snap-test'))
        self.assertTrue(retire_snapshot(dsn, 'snap-' + 'a' * 64 + '-' + 'b' * 32))
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("SELECT public.companion_retire_document('bank-shared','doc-old')")
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES ('bank-shared','batch_retain',%s::jsonb)", ('{"document_id":"doc-old"}',))
            db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES ('bank-shared','retain',%s::jsonb)", ('{"document_id":"doc-other"}',))
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES ('bank-shared','batch_retain','{}')")
        from services.memory.hindsight_fence import retire_document
        from uuid import uuid4
        bank, document, neighbor, operation = 'bank-' + 'a'*64, 'doc-' + 'b'*64, 'doc-' + 'c'*64, uuid4()
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("INSERT INTO public.async_operations (bank_id,operation_id,operation_type,result_metadata) VALUES (%s,%s,'batch_retain',jsonb_build_object('document_id',%s::text))",(bank,operation,document))
            db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES (%s,'retain',jsonb_build_object('document_id',%s::text))",(bank,document))
            db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES (%s,'retain',jsonb_build_object('document_id',%s::text))",(bank,neighbor))
        with psycopg.connect(dsn, autocommit=True) as db:
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("UPDATE public.async_operations SET status='cancelled' WHERE operation_id=%s",(operation,))
            db.execute('ALTER TABLE public.async_operations DISABLE TRIGGER companion_guard_cancel')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                retire_document(dsn,bank,document,operation)
            db.execute('ALTER TABLE public.async_operations ENABLE TRIGGER companion_guard_cancel')
        self.assertFalse(retire_document(dsn,bank,document,operation))
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("UPDATE public.async_operations SET status='completed' WHERE operation_id=%s",(operation,))
        self.assertFalse(retire_document(dsn,bank,document,operation))  # child still active
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("UPDATE public.async_operations SET status='completed' WHERE bank_id=%s AND result_metadata->>'document_id'=%s",(bank,document))
        self.assertTrue(retire_document(dsn,bank,document,operation))  # neighbor stays active
        with psycopg.connect(dsn, autocommit=True) as db:
            # Model a legacy operation admitted before document fencing.
            db.execute('ALTER TABLE public.async_operations DISABLE TRIGGER companion_guard_document_insert')
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                retire_document(dsn,bank,document,operation)
            db.execute("INSERT INTO public.async_operations (bank_id,operation_type,result_metadata) VALUES (%s,'retain','{}')",(bank,))
            db.execute('ALTER TABLE public.async_operations ENABLE TRIGGER companion_guard_document_insert')
        self.assertFalse(retire_document(dsn,bank,document,operation))
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute("UPDATE public.async_operations SET status='completed' WHERE bank_id=%s AND result_metadata='{}'::jsonb",(bank,))
        self.assertTrue(retire_document(dsn,bank,document,operation))
        race_doc, race_operation = 'doc-' + 'd'*64, uuid4()
        with psycopg.connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as executor:
            writer.execute("INSERT INTO public.async_operations (bank_id,operation_id,operation_type,result_metadata) VALUES (%s,%s,'batch_retain',jsonb_build_object('document_id',%s::text))",(bank,race_operation,race_doc))
            pending = executor.submit(retire_document,dsn,bank,race_doc,race_operation)
            self.assertFalse(pending.done())
            writer.commit()
            self.assertFalse(pending.result(timeout=5))
        with psycopg.connect(dsn, autocommit=True) as db:
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute("UPDATE public.async_operations SET status='pending' WHERE bank_id='snap-test'")
            db.execute("ALTER ROLE companion_hindsight SET default_transaction_isolation='repeatable read'")
        started = Event()
        try:
            with psycopg.connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as executor:
                writer.execute("INSERT INTO public.async_operations (bank_id,status) VALUES ('snap-race','processing')")
                def close_while_inserting():
                    started.set()
                    return retire_snapshot(dsn, 'snap-race')
                pending = executor.submit(close_while_inserting)
                self.assertTrue(started.wait(5))
                self.assertFalse(pending.done())
                writer.commit()
                self.assertFalse(pending.result(timeout=5), 'committed work must be visible after fence wait')
        finally:
            with psycopg.connect(dsn, autocommit=True) as db:
                db.execute('ALTER ROLE companion_hindsight RESET default_transaction_isolation')
