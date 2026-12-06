"""Persist actual profile-revision commit times before transaction IDs age out."""
import logging

from services.user_profile.request_gate import try_transaction_shared


class CommitTimeUnavailable(Exception):
    pass


def capture_pending(connection, limit=256, transaction_id=None, application_id=None):
    if type(limit) is not int or not 1 <= limit <= 4096:
        raise ValueError('invalid capture batch size')
    with connection.transaction():
        if connection.execute("SELECT current_setting('track_commit_timestamp')").fetchone()[0] != 'on':
            raise CommitTimeUnavailable('commit timestamp tracking is disabled')
        current = int(connection.execute('SELECT pg_current_xact_id()::text').fetchone()[0])
        processed = 0
        after = None
        while processed < limit:
            rows = connection.execute('''SELECT transaction_id::text FROM user_profile_commit_ledger
              WHERE committed_at IS NULL AND (%s::xid8 IS NULL OR transaction_id=%s::xid8)
                AND (%s::xid8 IS NOT NULL OR capture_error IS NULL)
                AND (%s::xid8 IS NULL OR transaction_id>%s::xid8)
              ORDER BY transaction_id FOR UPDATE LIMIT %s''',
              (transaction_id, transaction_id, transaction_id, after, after, limit-processed)).fetchall()
            if not rows:
                break
            for (xid,) in rows:
                after = xid
                owners = connection.execute('''SELECT DISTINCT c.app_id FROM user_profile_claim_revisions r
                    JOIN user_profile_claims c USING (claim_id) WHERE r.commit_transaction=%s::xid8
                    ORDER BY c.app_id''', (xid,)).fetchall()
                # An authority lease for one app cannot authorize a shared XID
                # covering another app (or an orphaned ledger entry).
                if application_id is not None and owners != [(application_id,)]:
                    if transaction_id is not None:
                        raise CommitTimeUnavailable('profile commit time is outside the leased application')
                    continue
                if any(not try_transaction_shared(connection, app) for (app,) in owners):
                    if transaction_id is not None:
                        raise CommitTimeUnavailable('profile commit time is temporarily gated')
                    continue
                processed += 1
                committed = None
                if abs(current - int(xid)) < 2**31:
                    committed = connection.execute('SELECT pg_xact_commit_timestamp(%s::xid)',
                                                   (str(int(xid) % 2**32),)).fetchone()[0]
                if committed is None:
                    if transaction_id is not None:
                        raise CommitTimeUnavailable('profile commit time is unavailable')
                    connection.execute('''UPDATE user_profile_commit_ledger SET capture_error=%s
                      WHERE transaction_id=%s::xid8''', ('commit timestamp unavailable', xid))
                    logging.error('Profile commit time unavailable; transaction %s quarantined', xid)
                    continue
                connection.execute('''UPDATE user_profile_commit_ledger SET committed_at=%s,capture_error=NULL
                  WHERE transaction_id=%s::xid8''', (committed, xid))
        return processed



def persist_revision(connection, claim_id, revision):
    row = connection.execute('''SELECT commit_transaction::text FROM user_profile_claim_revisions
      WHERE claim_id=%s AND revision=%s''', (claim_id, revision)).fetchone()
    if not row:
        raise CommitTimeUnavailable('profile revision is unavailable')
    if row[0] is not None:
        capture_pending(connection, transaction_id=row[0])
        captured = connection.execute('''SELECT committed_at FROM user_profile_commit_ledger
          WHERE transaction_id=%s::xid8''', (row[0],)).fetchone()
        if not captured or captured[0] is None:
            raise CommitTimeUnavailable('profile commit time is unavailable')
        return captured[0]
    raise CommitTimeUnavailable('legacy profile commit time is unavailable')
