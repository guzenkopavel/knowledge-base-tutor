"""Retire an isolated Hindsight snapshot and inspect its admitted work.

This boundary is specific to the pinned PostgreSQL-backed Hindsight adapter.
It is not a general deletion API: Memory must still wait for all work to stop,
delete the bank, and conditionally acknowledge cleanup in its own database.
"""
import re
from uuid import UUID

import psycopg


def retire_snapshot(database_url, bank):
    """Fence future submissions and report whether previously admitted work ended.

    The fence function validates its guards and locks the bank's durable fence
    row until this transaction commits. Every admission takes the same row lock,
    so the following query sees all operations admitted before the fence. A
    network failure after commit has an unknown outcome; calling again is safe.
    """
    if not database_url or not isinstance(bank, str) or not re.fullmatch(r'snap-[a-zA-Z0-9-]{1,128}', bank):
        raise ValueError('invalid snapshot fence configuration')
    with psycopg.connect(database_url, connect_timeout=5) as db:
        # If retirement waits for a preceding admission, the subsequent query
        # must take a fresh snapshot that includes its committed operation,
        # even when the role/database default is REPEATABLE READ.
        db.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        # An upstream transaction must not hold a worker lease indefinitely.
        # A timeout is an unknown outcome; the durable retirement is retried.
        db.execute("SET LOCAL lock_timeout = '5s'")
        db.execute("SET LOCAL statement_timeout = '15s'")
        db.execute('SELECT public.companion_retire_bank(%s)', (bank,))
        active = db.execute('''SELECT EXISTS (SELECT 1 FROM public.async_operations
          WHERE bank_id=%s AND (status IS NULL OR status NOT IN ('completed','failed')))''',
                            (bank,)).fetchone()[0]
    return not active


def retire_document(database_url, bank, document, operation):
    """Fence one shared-bank document and wait for its parent/child work."""
    if (not database_url or not isinstance(bank,str) or not re.fullmatch(r'bank-[0-9a-f]{64}',bank)
            or not isinstance(document,str) or not re.fullmatch(r'doc-[0-9a-f]{64}',document)):
        raise ValueError('invalid document fence configuration')
    operation = UUID(str(operation))
    with psycopg.connect(database_url, connect_timeout=5) as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        db.execute("SET LOCAL lock_timeout = '5s'")
        db.execute("SET LOCAL statement_timeout = '15s'")
        db.execute('SELECT public.companion_retire_document(%s,%s)', (bank,document))
        active = db.execute('''SELECT EXISTS (SELECT 1 FROM public.async_operations
          WHERE bank_id=%s AND (operation_id=%s OR result_metadata::jsonb->>'document_id'=%s
            OR (operation_type IN ('batch_retain','retain') AND result_metadata::jsonb->>'document_id' IS NULL))
            AND (status IS NULL OR status NOT IN ('completed','failed')))''',
                            (bank,operation,document)).fetchone()[0]
    return not active
