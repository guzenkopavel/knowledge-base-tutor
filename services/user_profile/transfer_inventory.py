"""Read-only scoped inventory for developing a User Profile transfer.

Counts are not an export, a consistent destination, or permission to cut over.
"""
import argparse
import json
import os

from psycopg import sql

from services.common.migrate import verify_migrations


SCOPED = frozenset({
    'applications', 'application_tenants', 'credentials', 'credential_tenants',
    'service_subject_grants', 'profile_dictionary_revisions', 'user_profile_state', 'user_profile_bootstrap_markers',
    'user_profile_intentions', 'user_profile_outbox', 'user_profile_claims',
    'user_profile_form_basis', 'user_profile_owner_cursors', 'user_profile_projection_grants',
    'user_profile_projection_snapshots', 'user_profile_import_items',
    'user_profile_source_barriers', 'user_profile_source_events',
    'user_profile_delegated_receipts', 'user_profile_confirmation_decisions',
    'user_profile_extraction_fences', 'user_profile_legacy_extraction_fences', 'user_profile_transfer_gates',
    'user_profile_personal_subjects', 'user_profile_personal_projections', 'user_profile_personal_intentions',
})
INDIRECT = frozenset({'user_profile_claim_revisions', 'user_profile_projection_cursors',
                      'user_profile_commit_ledger'})
GLOBAL = frozenset({'schema_migrations', 'user_profile_commit_boundary', 'user_profile_ownership_authority', 'user_profile_ownership_aborts',
                    'user_profile_ownership_decisions', 'user_profile_storage_identity',
                    'user_profile_owner_storage_bindings'})


def inventory(connection, app_id):
    """Count scoped and dependent rows in one snapshot; fail closed on schema drift."""
    if not isinstance(app_id, str) or not app_id or len(app_id) > 96:
        raise ValueError('invalid application')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return inventory_in_snapshot(connection, app_id)


def inventory_in_snapshot(connection, app_id):
    """Inspect a caller-owned, repeatable-read snapshot."""
    if not isinstance(app_id, str) or not app_id or len(app_id) > 96:
        raise ValueError('invalid application')
    verify_migrations(connection, 'user-profile')
    found = {row[0] for row in connection.execute('''SELECT c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')''').fetchall()}
    if found != SCOPED | INDIRECT | GLOBAL:
        raise ValueError('profile transfer inventory does not match database schema')
    if not connection.execute('SELECT 1 FROM applications WHERE app_id=%s', (app_id,)).fetchone():
        raise ValueError('application is unavailable')
    counts = {}
    for table in sorted(SCOPED):
        counts[table] = connection.execute(sql.SQL('SELECT count(*) FROM {} WHERE app_id=%s')
            .format(sql.Identifier(table)), (app_id,)).fetchone()[0]
    counts['user_profile_claim_revisions'] = connection.execute('''SELECT count(*)
        FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
        WHERE c.app_id=%s''', (app_id,)).fetchone()[0]
    counts['user_profile_projection_cursors'] = connection.execute('''SELECT count(*)
        FROM user_profile_projection_cursors c JOIN user_profile_projection_snapshots s USING (snapshot_id)
        WHERE s.app_id=%s''', (app_id,)).fetchone()[0]
    counts['user_profile_commit_ledger'] = connection.execute('''SELECT count(*)
        FROM user_profile_commit_ledger l WHERE EXISTS (
          SELECT 1 FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
          WHERE c.app_id=%s AND r.commit_transaction=l.transaction_id)''', (app_id,)).fetchone()[0]
    return {'counts': counts, 'shared_metadata': sorted(GLOBAL), 'authorizes_cutover': False}


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    args = parser.parse_args()
    try:
        with psycopg.connect(os.environ.get('DATABASE_URL', ''), connect_timeout=5) as connection:
            print(json.dumps(inventory(connection, args.app_id), sort_keys=True))
    except (ValueError, psycopg.Error):
        raise SystemExit('Profile transfer inventory unavailable') from None


if __name__ == '__main__':
    main()
