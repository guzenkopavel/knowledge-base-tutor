"""Capture PostgreSQL commit times durably for historical reads."""
import logging


class CommitTimeUnavailable(Exception):
    """A commit time cannot be established without guessing."""


def _persist_locked_time(connection, row):
    if row is None:
        raise CommitTimeUnavailable('publication ledger entry is unavailable')
    connection.execute('''UPDATE memory_commit_ledger SET committed_at=%s,capture_error=NULL
        WHERE transaction_id=%s::xid8 AND committed_at IS NULL''', (row[1], row[0]))
    return row[1]


def persist_record_commit_time(connection, record_id, revision):
    """Persist publication time under a lock before acknowledging a record."""
    row = connection.execute('''SELECT l.transaction_id::text,
            memory_knowledge_time(l.transaction_id)
        FROM memory_record_revisions r JOIN memory_commit_ledger l
          ON l.transaction_id=r.commit_transaction
        WHERE r.record_id=%s AND r.rev=%s FOR UPDATE OF l''', (record_id, revision)).fetchone()
    return _persist_locked_time(connection, row)


def persist_source_commit_time(connection, source_id, revision):
    """Persist the event revision's publication time before acknowledging it."""
    row = connection.execute('''SELECT l.transaction_id::text,
            memory_knowledge_time(l.transaction_id)
        FROM memory_event_sources s JOIN memory_event_revisions r ON
          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
          =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
        JOIN memory_commit_ledger l ON l.transaction_id=r.commit_transaction
        WHERE s.service_id=%s AND r.source_rev=%s FOR UPDATE OF l''', (source_id, revision)).fetchone()
    return _persist_locked_time(connection, row)


def persist_checkpoint_commit_time(connection, checkpoint_id):
    """Persist the checkpoint's publication time before returning it."""
    row = connection.execute('''SELECT l.transaction_id::text,
            memory_knowledge_time(l.transaction_id)
        FROM memory_checkpoints c JOIN memory_commit_ledger l
          ON l.transaction_id=c.commit_transaction
        WHERE c.checkpoint_id=%s FOR UPDATE OF l''', (checkpoint_id,)).fetchone()
    return _persist_locked_time(connection, row)


def stage_transaction(connection):
    """Stage the current transaction. Its row is visible only after commit."""
    return connection.execute('''INSERT INTO memory_commit_ledger (transaction_id)
        VALUES (pg_current_xact_id()) ON CONFLICT (transaction_id) DO UPDATE
        SET transaction_id=EXCLUDED.transaction_id RETURNING transaction_id::text''').fetchone()[0]


def capture_pending(connection, limit=256, transaction_id=None):
    """Persist commit timestamps for visible staged transactions.

    In batch mode an unresolvable row is quarantined so later rows can be
    recovered. An explicit retry still raises if its time is unavailable.
    No historical boundary is fabricated. Return the number of rows handled,
    including quarantined rows, so a full batch is followed by another pass.
    """
    if type(limit) is not int or not 1 <= limit <= 4096:
        raise ValueError('invalid capture batch size')
    with connection.transaction():
        if connection.execute("SELECT current_setting('track_commit_timestamp')").fetchone()[0] != 'on':
            raise CommitTimeUnavailable('commit timestamp tracking is disabled')
        current = int(connection.execute('SELECT pg_current_xact_id()::text').fetchone()[0])
        pending = connection.execute('''SELECT transaction_id::text FROM memory_commit_ledger
            WHERE committed_at IS NULL AND (%s::xid8 IS NULL OR transaction_id=%s::xid8)
              AND (%s::xid8 IS NOT NULL OR capture_error IS NULL)
            ORDER BY transaction_id FOR UPDATE SKIP LOCKED LIMIT %s''',
            (transaction_id,transaction_id,transaction_id,limit)).fetchall()
        for (pending_id,) in pending:
            age = current - int(pending_id)
            # A concurrently committed writer may have obtained its XID
            # after this recovery transaction began; a small negative age is
            # valid. PostgreSQL still has to return an actual commit time.
            committed = None
            error = None
            if abs(age) >= 2**31:
                error = 'transaction is too old to resolve unambiguously'
            else:
                committed = connection.execute('SELECT pg_xact_commit_timestamp(%s::xid)',
                                               (str(int(pending_id) % 2**32),)).fetchone()[0]
                if committed is None:
                    error = 'transaction commit timestamp is unavailable'
            if error:
                if transaction_id is not None:
                    raise CommitTimeUnavailable(error)
                connection.execute('UPDATE memory_commit_ledger SET capture_error=%s WHERE transaction_id=%s::xid8',
                                   (error, pending_id))
                logging.error('Memory commit time unavailable; transaction %s quarantined', pending_id)
                continue
            connection.execute('''UPDATE memory_commit_ledger SET committed_at=%s,capture_error=NULL
                WHERE transaction_id=%s::xid8 AND committed_at IS NULL''', (committed,pending_id))
        return len(pending)
