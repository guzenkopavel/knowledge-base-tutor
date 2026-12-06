"""Compare scoped profile snapshots; this does not fence or authorize cutover."""
import argparse
import hashlib
import json
import os
from uuid import uuid4

from psycopg import sql

from services.user_profile.transfer_inventory import SCOPED, inventory_in_snapshot


def _query(table):
    if table in SCOPED:
        return sql.SQL('SELECT to_jsonb(t)::text FROM {} t WHERE t.app_id=%s').format(sql.Identifier(table))
    return {
        'user_profile_claim_revisions': sql.SQL('''SELECT to_jsonb(r)::text
            FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
            WHERE c.app_id=%s'''),
        'user_profile_projection_cursors': sql.SQL('''SELECT to_jsonb(c)::text
            FROM user_profile_projection_cursors c JOIN user_profile_projection_snapshots s USING (snapshot_id)
            WHERE s.app_id=%s'''),
        'user_profile_commit_ledger': sql.SQL('''SELECT to_jsonb(l)::text FROM user_profile_commit_ledger l
            WHERE EXISTS (SELECT 1 FROM user_profile_claim_revisions r
            JOIN user_profile_claims c USING (claim_id)
            WHERE c.app_id=%s AND r.commit_transaction=l.transaction_id)'''),
    }[table]


def _fingerprint(connection, query, parameters=()):
    # C collation and session settings yield a stable row order and representation.
    # Length-prefixing prevents ambiguous concatenations. Neither rows nor digests
    # are returned to the operator.
    ordered = sql.SQL('SELECT value FROM ({}) AS rows(value) ORDER BY value COLLATE "C"').format(query)
    digest = hashlib.sha256()
    count = 0
    with connection.cursor(name='compare_' + uuid4().hex) as cursor:
        cursor.execute(ordered, parameters)
        for (value,) in cursor:
            encoded = value.encode('utf-8')
            digest.update(len(encoded).to_bytes(8, 'big'))
            digest.update(encoded)
            count += 1
    return count, digest.digest()


def _portable_revisions():
    # XIDs are meaningful only inside one PostgreSQL cluster. Preserve the
    # per-revision association with the captured commit time and error state
    # while comparing all other revision fields without their local XID.
    return sql.SQL('''SELECT ((to_jsonb(r)-'commit_transaction') || jsonb_build_object(
            'has_transaction',r.commit_transaction IS NOT NULL,
            'has_ledger',l.transaction_id IS NOT NULL,
            'committed_at',l.committed_at,'capture_error',l.capture_error))::text
        FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
        LEFT JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
        WHERE c.app_id=%s''')


def compare(source, destination, app_id):
    """Compare byte-equivalent stored rows, independently snapshotted on each DB.

    XIDs are database-local: a mismatch may be expected after a logical transfer.
    Even equality cannot prove that either snapshot remains current.
    """
    if source is destination:
        raise ValueError('independent connections required')
    with source.transaction(), destination.transaction():
        for connection in (source, destination):
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            connection.execute("SET LOCAL TIME ZONE 'UTC'")
            connection.execute("SET LOCAL DateStyle = 'ISO, YMD'")
            connection.execute("SET LOCAL IntervalStyle = 'iso_8601'")
            connection.execute("SET LOCAL bytea_output = 'hex'")
            connection.execute('SET LOCAL extra_float_digits = 3')
        inventories = [inventory_in_snapshot(db, app_id) for db in (source, destination)]
        tables = {}
        for table in sorted(inventories[0]['counts']):
            query = _query(table)
            left = _fingerprint(source, query, (app_id,))
            right = _fingerprint(destination, query, (app_id,))
            tables[table] = {'source_count': left[0], 'destination_count': right[0], 'identical': left == right}
        boundary = sql.SQL('SELECT to_jsonb(t)::text FROM user_profile_commit_boundary t')
        boundary_identical = _fingerprint(source, boundary) == _fingerprint(destination, boundary)
        portable = _portable_revisions()
        portable_revisions_identical = (_fingerprint(source, portable, (app_id,)) ==
                                        _fingerprint(destination, portable, (app_id,)))
        return {'tables': tables, 'commit_boundary_identical': boundary_identical,
                'portable_revisions_identical': portable_revisions_identical,
                'authorizes_cutover': False}


def main():
    import psycopg
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_id')
    args = parser.parse_args()
    try:
        with psycopg.connect(os.environ.get('SOURCE_DATABASE_URL', ''), connect_timeout=5) as source, \
             psycopg.connect(os.environ.get('DESTINATION_DATABASE_URL', ''), connect_timeout=5) as destination:
            print(json.dumps(compare(source, destination, args.app_id), sort_keys=True))
    except (ValueError, psycopg.Error):
        raise SystemExit('Profile snapshot comparison unavailable') from None


if __name__ == '__main__':
    main()
