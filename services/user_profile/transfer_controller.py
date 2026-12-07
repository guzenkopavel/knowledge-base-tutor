"""Internal building block for a Profile owner transition.

The controller verifies storage identities against the authority on each
operation. All serving processes must enforce authority and owner gates.
"""
import psycopg

from services.common.migrate import verify_migrations
from services.user_profile.ownership_authority import _commit_verified, bound_storage, lease, require_storage, reserve
from services.user_profile.transfer_preflight import guarded_preflight


def reserve_and_close_source(authority_dsn, source_dsn, app_id, source_owner,
                             target_owner, expected_epoch, transition_id, *, expected_source_identity=None):
    """Reserve a transition and close its source; safe to retry before commit.

    Owner identifiers and DSNs must be bound by trusted configuration. The
    authority row stays locked while closing the local gate; this operation
    does not copy, decide ownership, or authorize opening the target.
    """
    from uuid import UUID
    from services.user_profile.request_gate import close_for_transfer

    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(source_dsn, autocommit=True, connect_timeout=5) as source:
        verify_migrations(authority, 'user-profile')
        verify_migrations(source, 'user-profile')
        _verify_identities((source,), (expected_source_identity,))
        with authority.transaction():
            _require_bound(authority, ((source_owner, source),))
            bound_storage(authority, target_owner)
        reserve(authority, app_id, source_owner, target_owner, expected_epoch, transition_id)
        with authority.transaction():
            _require_bound(authority, ((source_owner, source),))
            bound_storage(authority, target_owner)
            current = authority.execute('''SELECT owner_id,epoch,transition_id,target_id
                FROM user_profile_ownership_authority WHERE app_id=%s FOR SHARE''', (app_id,)).fetchone()
            if current != (source_owner, expected_epoch, UUID(str(transition_id)), target_owner):
                raise ValueError('profile authority conflict')
            gate = source.execute('SELECT closed,epoch,closure_transition FROM user_profile_transfer_gates WHERE app_id=%s',
                                  (app_id,)).fetchone()
            if not gate:
                raise ValueError('source application unavailable')
            replayed = bool(gate[0])
            if replayed and gate[2] != UUID(str(transition_id)):
                raise ValueError('source gate belongs to another transition')
            if not replayed and not close_for_transfer(source, app_id, transition_id):
                raise ValueError('profile owner is busy')
            authority.execute('SELECT 1')
            return {'owner_id':source_owner, 'epoch':expected_epoch,
                    'source_closed':True, 'replayed':replayed, 'authorizes_cutover':False}


def copy_reserved_source(authority_dsn, source_dsn, target_dsn, app_id, source_owner,
                         target_owner, expected_epoch, transition_id, *, replace_existing=False,
                         expected_identities=None):
    """Copy only under the matching pending reservation; never open a gate.

    The caller is responsible for trusted owner-to-DSN bindings and must
    separately verify, commit, and publish the transition. If this operation is
    interrupted, revalidate the reservation and repeat the closed copy.
    """
    from uuid import UUID
    from services.user_profile.transfer_copy import copy_closed_app_to_store, replace_closed_app
    if type(replace_existing) is not bool:
        raise ValueError('invalid copy mode')
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(source_dsn, connect_timeout=5) as source, \
         psycopg.connect(target_dsn, connect_timeout=5) as target, \
         psycopg.connect(target_dsn, autocommit=True, connect_timeout=5) as allocator:
        verify_migrations(authority, 'user-profile')
        if expected_identities is not None:
            _verify_identities((source,target,allocator), (expected_identities[0],expected_identities[1],expected_identities[1]))
            source.commit()
            target.commit()
        with authority.transaction():
            _require_bound(authority, ((source_owner, source), (target_owner, target), (target_owner, allocator)))
            from services.user_profile.transfer_copy import _endpoint
            authority_endpoint, target_endpoint = _endpoint(authority), _endpoint(target)
            source.commit()
            target.commit()
            current = authority.execute('''SELECT owner_id,epoch,transition_id,target_id
                FROM user_profile_ownership_authority WHERE app_id=%s FOR SHARE''', (app_id,)).fetchone()
            if current != (source_owner, expected_epoch, UUID(str(transition_id)), target_owner):
                raise ValueError('profile authority conflict')
            copier = replace_closed_app if replace_existing else copy_closed_app_to_store
            synchronize = replace_existing and authority_endpoint != target_endpoint
            if synchronize:
                # The reservation prevents operator changes while the source
                # is compared with the central credential registry. Never
                # overwrite the authority database from an owner copy.
                from services.user_profile.transfer_copy import REGISTRY
                from services.user_profile.transfer_compare import _fingerprint, _query
                for db in (authority, source):
                    db.execute("SET LOCAL TIME ZONE 'UTC'")
                    db.execute("SET LOCAL DateStyle = 'ISO, YMD'")
                    db.execute("SET LOCAL IntervalStyle = 'iso_8601'")
                    db.execute("SET LOCAL bytea_output = 'hex'")
                    db.execute('SET LOCAL extra_float_digits = 3')
                if any(_fingerprint(authority,_query(table),(app_id,)) !=
                       _fingerprint(source,_query(table),(app_id,)) for table in REGISTRY):
                    raise ValueError('source registry differs from authority')
                source.commit()
            result = (copier(source, target, allocator, app_id, synchronize_registry=True)
                      if synchronize else copier(source, target, allocator, app_id))
            authority.execute('SELECT 1')
            return result


def commit_closed_copy(authority_dsn, source_dsn, target_dsn, app_id,
                       source_owner, target_owner, expected_epoch, transition_id, *, expected_identities=None):
    """Verify both closed owners, then atomically record the owner decision."""
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(source_dsn, autocommit=True, connect_timeout=5) as source_guard, \
         psycopg.connect(target_dsn, autocommit=True, connect_timeout=5) as target_guard, \
         psycopg.connect(source_dsn, connect_timeout=5) as source, \
         psycopg.connect(target_dsn, connect_timeout=5) as target:
        verify_migrations(authority, 'user-profile')
        if expected_identities is not None:
            _verify_identities((source_guard,target_guard,source,target),
                               (expected_identities[0],expected_identities[1],expected_identities[0],expected_identities[1]))
            source.commit()
            target.commit()
        with guarded_preflight(source_guard, target_guard, source, target, app_id) as checked:
            with authority.transaction():
                _require_bound(authority, ((source_owner, source_guard), (target_owner, target_guard)))
                # A lost gate session must not be silently treated as a
                # successful fenced verification.
                source_guard.execute('SELECT 1')
                target_guard.execute('SELECT 1')
                decision = _commit_verified(authority, app_id, source_owner, target_owner,
                                            expected_epoch, transition_id, checked['destination_epoch'])
                source_guard.execute('SELECT 1')
                target_guard.execute('SELECT 1')
        return {**decision, 'destination_open': False}


def open_committed_target(authority_dsn, target_dsn, app_id, target_owner, expected_epoch, transition_id,
                          *, expected_target_identity=None):
    """Open only the destination version named by the committed decision.

    All serving and operator processes must enforce authority leases; otherwise
    a locally open gate alone cannot establish the current global owner.
    """
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(target_dsn, autocommit=True, connect_timeout=5) as target:
        verify_migrations(authority, 'user-profile')
        verify_migrations(target, 'user-profile')
        _verify_identities((target,), (expected_target_identity,))
        with lease(authority, app_id, target_owner) as current:
            _require_bound(authority, ((target_owner, target),))
            if current['epoch'] != expected_epoch + 1:
                raise ValueError('profile owner epoch changed')
            row = authority.execute('''SELECT target_owner,source_epoch,destination_gate_epoch
                FROM user_profile_ownership_decisions WHERE app_id=%s AND transition_id=%s''',
                (app_id, transition_id)).fetchone()
            if not row or row[:2] != (target_owner, expected_epoch) or row[2] is None:
                raise ValueError('verified profile decision unavailable')
            gate_epoch = row[2]
            with target.transaction():
                locked = target.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))',
                    ('companion:user-profile:request:' + app_id,)).fetchone()[0]
                if not locked:
                    raise ValueError('profile owner is busy')
                gate = target.execute('''SELECT closed,epoch FROM user_profile_transfer_gates
                    WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
                if gate == (False, gate_epoch+1):
                    return {'owner_id': target_owner, 'epoch': current['epoch'], 'replayed': True}
                if gate != (True, gate_epoch):
                    raise ValueError('destination gate changed')
                authority.execute('SELECT 1')
                target.execute('''UPDATE user_profile_transfer_gates SET closed=false,epoch=epoch+1,closure_transition=NULL
                    WHERE app_id=%s''', (app_id,))
                authority.execute('SELECT 1')
                return {'owner_id': target_owner, 'epoch': current['epoch'], 'replayed': False}


def recover_committed(authority_dsn, target_dsn, routes_path, app_id, target_owner,
                      expected_epoch, transition_id, *, expected_target_identity=None):
    """Resume after a committed decision, including an interrupted publication."""
    from services.user_profile.publish_storage_route import publish
    opened = open_committed_target(authority_dsn, target_dsn, app_id, target_owner,
                                   expected_epoch, transition_id, expected_target_identity=expected_target_identity)
    published = publish(authority_dsn, target_dsn, routes_path, app_id, target_owner,
                        expected_epoch, transition_id, expected_target_identity=expected_target_identity)
    return {'owner_id':published['owner_id'], 'epoch':published['epoch'],
            'opening_replayed':opened['replayed'], 'route_published':True}


def abort_reserved(authority_dsn, source_dsn, app_id, source_owner, target_owner,
                   expected_epoch, transition_id, *, expected_source_identity=None):
    """Cancel an uncommitted reservation and reopen only its own source gate."""
    from uuid import UUID
    transition_id = UUID(str(transition_id))
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(source_dsn, autocommit=True, connect_timeout=5) as source:
        verify_migrations(authority, 'user-profile')
        verify_migrations(source, 'user-profile')
        _verify_identities((source,), (expected_source_identity,))
        with authority.transaction():
            row = authority.execute('''SELECT owner_id,epoch,transition_id,target_id
                FROM user_profile_ownership_authority WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
            _require_bound(authority, ((source_owner, source),))
            old = authority.execute('''SELECT source_owner,target_owner,source_epoch
                FROM user_profile_ownership_aborts WHERE app_id=%s AND transition_id=%s''',
                (app_id, transition_id)).fetchone()
            if old is not None:
                if old != (source_owner, target_owner, expected_epoch) or row != (source_owner, expected_epoch, None, None):
                    raise ValueError('profile abort conflict')
                gate = source.execute('''SELECT closed,closure_transition FROM user_profile_transfer_gates
                    WHERE app_id=%s''', (app_id,)).fetchone()
                if gate != (False, None):
                    raise ValueError('source gate unavailable after abort')
                return {'owner_id':source_owner, 'epoch':expected_epoch, 'replayed':True}
            if row != (source_owner, expected_epoch, transition_id, target_owner):
                raise ValueError('profile authority conflict')
            with source.transaction():
                locked = source.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))',
                    ('companion:user-profile:request:' + app_id,)).fetchone()[0]
                if not locked:
                    raise ValueError('profile owner is busy')
                gate = source.execute('''SELECT closed,epoch,closure_transition FROM user_profile_transfer_gates
                    WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
                if not gate or (gate[0] and gate[2] != transition_id) or (not gate[0] and gate[2] is not None):
                    raise ValueError('source gate belongs to another transition')
                if gate[0]:
                    if gate[1] >= 2**63-1:
                        raise ValueError('source gate epoch exhausted')
                    authority.execute('SELECT 1')
                    source.execute('''UPDATE user_profile_transfer_gates
                        SET closed=false,epoch=epoch+1,closure_transition=NULL WHERE app_id=%s''', (app_id,))
                authority.execute('SELECT 1')
            authority.execute('''INSERT INTO user_profile_ownership_aborts
                (app_id,transition_id,source_owner,target_owner,source_epoch) VALUES (%s,%s,%s,%s,%s)''',
                (app_id,transition_id,source_owner,target_owner,expected_epoch))
            authority.execute('''UPDATE user_profile_ownership_authority SET transition_id=NULL,target_id=NULL
                WHERE app_id=%s''', (app_id,))
            return {'owner_id':source_owner, 'epoch':expected_epoch, 'replayed':False}


def _verify_identities(connections, expected):
    from services.user_profile.transfer_copy import _storage_identity
    for connection, identity in zip(connections, expected):
        if identity is not None and _storage_identity(connection) != identity:
            raise ValueError('profile owner storage identity changed')


def _require_bound(authority, owners):
    """Lock each owner binding and verify the actual open database connection."""
    from services.user_profile.transfer_copy import _storage_identity
    for owner, connection in owners:
        require_storage(authority, owner, _storage_identity(connection))
