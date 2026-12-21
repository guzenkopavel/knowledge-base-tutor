"""Copy a closed app into a Profile store without opening its destination.

This is not a cutover protocol. In particular, closing the source does not
prove that an external operation whose sessions were lost has completed.
The destination remains closed and must not be served by this operation.
"""
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from services.common.migrate import verify_migrations
from services.user_profile.transfer_inventory import SCOPED, INDIRECT, GLOBAL, inventory_in_snapshot


ORDER = (
    'applications', 'application_tenants', 'credentials', 'credential_tenants', 'user_profile_bootstrap_markers',
    'service_subject_grants', 'profile_dictionary_revisions', 'user_profile_transfer_gates',
    'user_profile_state', 'user_profile_claims', 'user_profile_form_basis',
    'user_profile_intentions', 'user_profile_outbox', 'user_profile_owner_cursors',
    'user_profile_projection_grants', 'user_profile_projection_snapshots',
    'user_profile_projection_cursors', 'user_profile_import_items', 'user_profile_source_barriers',
    'user_profile_source_events', 'user_profile_delegated_receipts',
    'user_profile_confirmation_decisions', 'user_profile_extraction_fences',
    'user_profile_legacy_extraction_fences', 'user_profile_claim_revisions',
    'user_profile_personal_subjects', 'user_profile_personal_projections', 'user_profile_personal_intentions',
)


def _rows(table):
    if table in SCOPED:
        return sql.SQL('SELECT t.* FROM {} t WHERE t.app_id=%s').format(sql.Identifier(table))
    if table == 'user_profile_claim_revisions':
        return sql.SQL('''SELECT r.* FROM user_profile_claim_revisions r
            JOIN user_profile_claims c USING (claim_id) WHERE c.app_id=%s''')
    if table == 'user_profile_projection_cursors':
        return sql.SQL('''SELECT c.* FROM user_profile_projection_cursors c
            JOIN user_profile_projection_snapshots s USING (snapshot_id) WHERE s.app_id=%s''')
    raise ValueError('unknown transfer table')


def _binary_copy(source, destination, query, target, app_id):
    copy_out = sql.SQL('COPY ({}) TO STDOUT WITH (FORMAT BINARY)').format(query)
    copy_in = sql.SQL('COPY {} FROM STDIN WITH (FORMAT BINARY)').format(sql.Identifier(target))
    with source.cursor() as left, destination.cursor() as right:
        with left.copy(copy_out, (app_id,)) as exported, right.copy(copy_in) as imported:
            for chunk in exported:
                imported.write(chunk)


def _endpoint(connection):
    return connection.execute('SELECT inet_server_addr()::text,inet_server_port(),current_database()').fetchone()


def _storage_identity(connection):
    rows = connection.execute('SELECT storage_id FROM user_profile_storage_identity').fetchall()
    if len(rows) != 1 or rows[0][0] is None:
        raise ValueError('profile storage identity unavailable')
    return rows[0][0]


def copy_closed_app_to_empty(source, destination, allocator, app_id):
    """Copy a consistent snapshot to an empty destination; never opens either gate.

    The caller must keep the destination offline and separately fence external
    operations. Connections must be distinct and idle; allocator must be an
    autocommit connection to the same destination server.
    """
    return _copy(source, destination, allocator, app_id, require_empty_store=True)


def copy_closed_app_to_store(source, destination, allocator, app_id):
    """Copy into an existing store, provided this application's scope is empty.

    Other apps may remain present. The operation does not authorize routing or
    opening the copied application, and still requires external-work fencing.
    """
    return _copy(source, destination, allocator, app_id, require_empty_store=False)


def replace_closed_app(source, destination, allocator, app_id, *, synchronize_registry=False):
    """Replace a closed stale copy; registry sync needs authority validation.

    Both owners must be fenced by the caller. Only a controller which has
    verified the source against the central registry may request synchronization.
    This operation does not authorize switching routes or opening the destination.
    """
    return _copy(source, destination, allocator, app_id, require_empty_store=False, replace_existing=True,
                 synchronize_registry=synchronize_registry)


REGISTRY = frozenset({'applications', 'application_tenants', 'credentials', 'credential_tenants'})


def _remove_scoped_copy(destination, app_id):
    old_xids = [row[0] for row in destination.execute('''SELECT DISTINCT r.commit_transaction::text
        FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
        WHERE c.app_id=%s AND r.commit_transaction IS NOT NULL''', (app_id,)).fetchall()]
    for table in reversed(ORDER):
        if table in REGISTRY:
            continue
        if table == 'user_profile_claim_revisions':
            destination.execute('''DELETE FROM user_profile_claim_revisions r USING user_profile_claims c
                WHERE r.claim_id=c.claim_id AND c.app_id=%s''', (app_id,))
        elif table == 'user_profile_projection_cursors':
            destination.execute('''DELETE FROM user_profile_projection_cursors c USING user_profile_projection_snapshots s
                WHERE c.snapshot_id=s.snapshot_id AND s.app_id=%s''', (app_id,))
        else:
            destination.execute(sql.SQL('DELETE FROM {} WHERE app_id=%s').format(sql.Identifier(table)), (app_id,))
    for xid in old_xids:
        destination.execute('''DELETE FROM user_profile_commit_ledger l WHERE l.transaction_id=%s::xid8
            AND NOT EXISTS (SELECT 1 FROM user_profile_claim_revisions r WHERE r.commit_transaction=l.transaction_id)''',
            (xid,))


def _copy(source, destination, allocator, app_id, *, require_empty_store, replace_existing=False,
          synchronize_registry=False):
    if type(synchronize_registry) is not bool or (synchronize_registry and not replace_existing):
        raise ValueError('invalid registry synchronization')
    if len({id(source), id(destination), id(allocator)}) != 3 or not allocator.autocommit:
        raise ValueError('three independent connections are required')
    if any(db.info.transaction_status != TransactionStatus.IDLE for db in (source, destination, allocator)):
        raise ValueError('transfer requires idle connections')
    if set(ORDER) != (SCOPED | INDIRECT) - {'user_profile_commit_ledger'}:
        raise ValueError('transfer table list is incomplete')
    source_id, dest_id, allocator_id = (_endpoint(db) for db in (source, destination, allocator))
    identities = [_storage_identity(db) for db in (source, destination, allocator)]
    # Caller supplies idle connections; endpoint reads above start transactions.
    source.commit()
    destination.commit()
    if (source_id == dest_id or dest_id != allocator_id or None in source_id[:2] or None in dest_id[:2]
            or identities[0] == identities[1] or identities[1] != identities[2]):
        raise ValueError('source and destination servers must be distinct')
    source_version = int(source.execute("SELECT current_setting('server_version_num')").fetchone()[0]) // 10000
    dest_version = int(destination.execute("SELECT current_setting('server_version_num')").fetchone()[0]) // 10000
    source.commit()
    destination.commit()
    if source_version != dest_version:
        raise ValueError('binary transfer requires matching PostgreSQL major versions')
    with source.transaction(), destination.transaction():
        source.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        inventory = inventory_in_snapshot(source, app_id)
        verify_migrations(destination, 'user-profile')
        target_tables = {row[0] for row in destination.execute('''SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p')''').fetchall()}
        if target_tables != SCOPED | INDIRECT | GLOBAL:
            raise ValueError('destination schema is not eligible')
        all_tables = sorted(SCOPED | INDIRECT)
        destination.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE').format(
            sql.SQL(',').join(map(sql.Identifier, all_tables))))
        if replace_existing:
            from services.user_profile.transfer_compare import _fingerprint, _query
            for db in (source, destination):
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL DateStyle = 'ISO, YMD'")
                db.execute("SET LOCAL IntervalStyle = 'iso_8601'")
                db.execute("SET LOCAL bytea_output = 'hex'")
                db.execute('SET LOCAL extra_float_digits = 3')
            checked_registry = frozenset() if synchronize_registry else REGISTRY
            if any(_fingerprint(source, _query(table), (app_id,)) !=
                   _fingerprint(destination, _query(table), (app_id,)) for table in checked_registry):
                raise ValueError('destination registry differs')
            if synchronize_registry:
                source_app=source.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',(app_id,)).fetchone()
                target_app=destination.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',(app_id,)).fetchone()
                source_tenants={row[0] for row in source.execute('SELECT tenant_id FROM application_tenants WHERE app_id=%s',(app_id,))}
                target_tenants={row[0] for row in destination.execute('SELECT tenant_id FROM application_tenants WHERE app_id=%s',(app_id,))}
                if (not source_app or not target_app or target_app[0] > source_app[0]
                        or target_app[0] == source_app[0] and target_app[1] != source_app[1]
                        or not target_tenants.issubset(source_tenants)):
                    raise ValueError('destination registry conflicts with source')
            if destination.execute('SELECT closed FROM user_profile_transfer_gates WHERE app_id=%s',
                                   (app_id,)).fetchone() != (True,):
                raise ValueError('destination application is not closed')
            if destination.execute('''SELECT 1 FROM user_profile_outbox WHERE app_id=%s AND delivered_at IS NULL
                UNION ALL SELECT 1 FROM user_profile_confirmation_decisions WHERE app_id=%s AND resolved_at IS NULL
                LIMIT 1''', (app_id,app_id)).fetchone():
                raise ValueError('destination has unresolved external work')
            if destination.execute('SELECT 1 FROM pg_prepared_xacts WHERE database=current_database() LIMIT 1').fetchone():
                raise ValueError('destination has prepared transactions')
        elif require_empty_store:
            for table in all_tables:
                if destination.execute(sql.SQL('SELECT 1 FROM {} LIMIT 1').format(sql.Identifier(table))).fetchone():
                    raise ValueError('destination is not empty')
        else:
            for table in sorted(SCOPED):
                if destination.execute(sql.SQL('SELECT 1 FROM {} WHERE app_id=%s LIMIT 1')
                        .format(sql.Identifier(table)), (app_id,)).fetchone():
                    raise ValueError('destination application scope is not empty')
        gate = source.execute('SELECT closed FROM user_profile_transfer_gates WHERE app_id=%s', (app_id,)).fetchone()
        if not gate or not gate[0]:
            raise ValueError('source application is not closed')
        if source.execute('''SELECT 1 FROM user_profile_outbox WHERE app_id=%s AND delivered_at IS NULL
            UNION ALL SELECT 1 FROM user_profile_confirmation_decisions WHERE app_id=%s AND resolved_at IS NULL
            LIMIT 1''', (app_id,app_id)).fetchone():
            raise ValueError('source has unresolved external work')
        if source.execute('SELECT 1 FROM pg_prepared_xacts WHERE database=current_database() LIMIT 1').fetchone():
            raise ValueError('source has prepared transactions')
        clocks = source.execute('''SELECT DISTINCT r.commit_transaction::text,l.committed_at,l.capture_error
            FROM user_profile_claim_revisions r JOIN user_profile_claims c USING (claim_id)
            LEFT JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
            WHERE c.app_id=%s AND r.commit_transaction IS NOT NULL''', (app_id,)).fetchall()
        if any(committed is None or error is not None for _,committed,error in clocks):
            raise ValueError('source has unresolved commit times')
        boundary = source.execute('SELECT migrated_at FROM user_profile_commit_boundary').fetchall()
        if len(boundary) != 1:
            raise ValueError('source commit boundary is unavailable')
        # IDs are allocated in committed destination transactions; old XIDs
        # must never be inserted into the target cluster's namespace.
        xid_map = []
        for old,committed,_ in clocks:
            with allocator.transaction():
                new = allocator.execute('SELECT pg_current_xact_id()::text').fetchone()[0]
            xid_map.append((old,new,committed))
        if replace_existing:
            # The destination is exclusively locked and closed.  Disable the
            # immutable revision guard only for this transactional replacement;
            # rollback restores both the old rows and the trigger state.
            destination.execute('ALTER TABLE profile_dictionary_revisions DISABLE TRIGGER profile_dictionary_immutable_revision')
            _remove_scoped_copy(destination, app_id)
            if synchronize_registry:
                destination.execute('DELETE FROM credential_tenants WHERE app_id=%s', (app_id,))
                destination.execute('DELETE FROM credentials WHERE app_id=%s', (app_id,))
                destination.execute('UPDATE applications SET config_revision=%s,config=%s WHERE app_id=%s',
                                    (source_app[0], Jsonb(source_app[1]), app_id))
                for tenant in sorted(source_tenants-target_tenants):
                    destination.execute('INSERT INTO application_tenants(app_id,tenant_id) VALUES (%s,%s)',(app_id,tenant))
        if require_empty_store:
            destination.execute('UPDATE user_profile_commit_boundary SET migrated_at=%s', (boundary[0][0],))
        destination.execute('ALTER TABLE applications DISABLE TRIGGER profile_seed_dictionary_on_application')
        destination.execute('ALTER TABLE applications DISABLE TRIGGER user_profile_application_transfer_gate')
        destination.execute('''CREATE TEMP TABLE profile_transfer_revision_stage
            (LIKE user_profile_claim_revisions INCLUDING DEFAULTS) ON COMMIT DROP''')
        for table in ORDER:
            if replace_existing and table in REGISTRY and not (synchronize_registry and table in ('credentials','credential_tenants')):
                continue
            target = 'profile_transfer_revision_stage' if table == 'user_profile_claim_revisions' else table
            _binary_copy(source, destination, _rows(table), target, app_id)
        destination.execute('''CREATE TEMP TABLE profile_transfer_xids
            (old_xid xid8 PRIMARY KEY, new_xid xid8 NOT NULL, committed_at timestamptz NOT NULL) ON COMMIT DROP''')
        with destination.cursor() as cursor:
            cursor.executemany('INSERT INTO profile_transfer_xids VALUES (%s::xid8,%s::xid8,%s)', xid_map)
        destination.execute('''UPDATE profile_transfer_revision_stage s SET commit_transaction=m.new_xid
            FROM profile_transfer_xids m WHERE s.commit_transaction=m.old_xid''')
        destination.execute('''INSERT INTO user_profile_commit_ledger(transaction_id,committed_at)
            SELECT new_xid,committed_at FROM profile_transfer_xids''')
        destination.execute('ALTER TABLE user_profile_claim_revisions DISABLE TRIGGER user_profile_revision_commit')
        destination.execute('INSERT INTO user_profile_claim_revisions SELECT * FROM profile_transfer_revision_stage')
        destination.execute('ALTER TABLE user_profile_claim_revisions ENABLE TRIGGER user_profile_revision_commit')
        destination.execute('ALTER TABLE applications ENABLE TRIGGER profile_seed_dictionary_on_application')
        destination.execute('ALTER TABLE applications ENABLE TRIGGER user_profile_application_transfer_gate')
        if replace_existing:
            destination.execute('ALTER TABLE profile_dictionary_revisions ENABLE TRIGGER profile_dictionary_immutable_revision')
        return {'counts':inventory['counts'], 'authorizes_cutover':False}
