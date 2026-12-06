"""Read-only diagnostic for a future scoped User Profile migration.

This is not a cutover protocol: its snapshot cannot fence new requests or
establish that another store has applied the same changes.
"""
import argparse
import json
import os

from services.common.migrate import verify_migrations


def audit(connection, app_id):
    """Return aggregate hazards from one consistent snapshot, without subject data."""
    if not isinstance(app_id, str) or not app_id or len(app_id) > 96:
        raise ValueError('invalid application')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        verify_migrations(connection, 'user-profile')
        if not connection.execute('SELECT 1 FROM applications WHERE app_id=%s', (app_id,)).fetchone():
            raise ValueError('application is unavailable')
        unresolved = connection.execute('''SELECT count(*) FROM user_profile_confirmation_decisions
            WHERE app_id=%s AND resolved_at IS NULL''', (app_id,)).fetchone()[0]
        notices = connection.execute('''SELECT count(*) FROM user_profile_outbox
            WHERE app_id=%s AND delivered_at IS NULL''', (app_id,)).fetchone()[0]
        active_notices = connection.execute('''SELECT count(*) FROM user_profile_outbox
            WHERE app_id=%s AND delivered_at IS NULL AND lease_id IS NOT NULL
              AND lease_until > clock_timestamp()''', (app_id,)).fetchone()[0]
        # Prepared transactions belong to the whole database; their resource
        # identifiers must not be exposed or attributed to an application.
        prepared = connection.execute('''SELECT count(*) FROM pg_prepared_xacts
            WHERE database=current_database()''').fetchone()[0]
        clocks = connection.execute('''SELECT count(DISTINCT r.commit_transaction) FILTER
              (WHERE l.transaction_id IS NULL OR l.committed_at IS NULL),
            count(DISTINCT r.commit_transaction) FILTER (WHERE l.capture_error IS NOT NULL)
            FROM user_profile_claim_revisions r JOIN user_profile_claims c ON c.claim_id=r.claim_id
            LEFT JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
            WHERE c.app_id=%s AND r.commit_transaction IS NOT NULL''', (app_id,)).fetchone()
        return {'unresolved_confirmations': unresolved, 'undelivered_notices': notices,
                'active_notice_leases': active_notices, 'database_prepared_transactions': prepared,
                'unconfirmed_commit_times': clocks[0], 'commit_time_errors': clocks[1],
                'authorizes_cutover': False}


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    args = parser.parse_args()
    try:
        with psycopg.connect(os.environ.get('DATABASE_URL', ''), connect_timeout=5) as connection:
            print(json.dumps(audit(connection, args.app_id), sort_keys=True))
    except (ValueError, psycopg.Error):
        # Connection details and user data are never printed by this command.
        raise SystemExit('Profile migration audit unavailable') from None


if __name__ == '__main__':
    main()
