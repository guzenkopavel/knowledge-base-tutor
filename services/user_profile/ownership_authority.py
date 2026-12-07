"""Durable transition reservations in the configured authority database.

Authority enforcement is optional in the current service configuration. A
reservation alone never authorizes opening a destination or changing an
application's owner. Identifiers are opaque names, never connection strings.
"""
import re
from contextlib import contextmanager
from uuid import UUID

from psycopg.pq import TransactionStatus

_OWNER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')


def _owner(value):
    if not isinstance(value, str) or not _OWNER.fullmatch(value):
        raise ValueError('invalid profile owner identifier')
    return value


def bind_storage(connection, owner_id, storage_id):
    """Register an immutable owner-to-storage identity; same binding replays."""
    _owner(owner_id)
    try:
        storage_id = UUID(str(storage_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('invalid profile storage identity') from None
    with connection.transaction():
        connection.execute('''INSERT INTO user_profile_owner_storage_bindings(owner_id,storage_id)
            VALUES (%s,%s) ON CONFLICT DO NOTHING''', (owner_id,storage_id))
        row = connection.execute('''SELECT storage_id FROM user_profile_owner_storage_bindings
            WHERE owner_id=%s FOR SHARE''', (owner_id,)).fetchone()
        if not row or row[0] != storage_id:
            raise ValueError('profile owner storage binding conflict')
    return {'owner_id': owner_id, 'storage_id': str(storage_id)}


def bound_storage(connection, owner_id):
    """Read the registered identity while the caller holds the owner lease."""
    _owner(owner_id)
    row = connection.execute('''SELECT storage_id FROM user_profile_owner_storage_bindings
        WHERE owner_id=%s FOR SHARE''', (owner_id,)).fetchone()
    if not row:
        raise ValueError('profile owner storage binding unavailable')
    return row[0]


def require_storage(connection, owner_id, storage_id):
    """Fail closed for an unknown or mismatched owner identity."""
    if bound_storage(connection, owner_id) != storage_id:
        raise ValueError('profile owner storage binding unavailable')


def bootstrap(connection, app_id, owner_id):
    """Initialize once; a conflicting existing owner must not be overwritten."""
    _owner(owner_id)
    with connection.transaction():
        connection.execute('''INSERT INTO user_profile_ownership_authority(app_id,owner_id,epoch)
            VALUES (%s,%s,0) ON CONFLICT(app_id) DO NOTHING''', (app_id, owner_id))
        row = connection.execute('''SELECT owner_id,epoch,transition_id,target_id
            FROM user_profile_ownership_authority WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
        if not row or row[0] != owner_id or row[1] != 0 or row[2] is not None:
            raise ValueError('profile authority already initialized')
        return {'owner_id': row[0], 'epoch': row[1]}


@contextmanager
def lease(connection, app_id, expected_owner):
    """Hold a shared authority row lock for one cooperative operation.

    A caller must additionally fence durable external operations after loss of
    this connection. Only a fresh autocommit connection is accepted, avoiding
    a stale snapshot or an outer transaction retaining the lease accidentally.
    """
    _owner(expected_owner)
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('authority lease requires an idle autocommit connection')
    with connection.transaction():
        row = connection.execute('''SELECT owner_id,epoch,transition_id
            FROM user_profile_ownership_authority WHERE app_id=%s FOR SHARE''', (app_id,)).fetchone()
        if not row or row[0] != expected_owner or row[2] is not None:
            raise ValueError('profile authority unavailable')
        yield {'owner_id': row[0], 'epoch': row[1]}


def reserve(connection, app_id, owner_id, target_id, expected_epoch, transition_id):
    """CAS reserve; retries with the same transition are idempotent."""
    _owner(owner_id)
    _owner(target_id)
    if owner_id == target_id or type(expected_epoch) is not int or not 0 <= expected_epoch < 2**63-1:
        raise ValueError('invalid profile transition')
    try:
        transition_id = UUID(str(transition_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('invalid profile transition') from None
    with connection.transaction():
        row = connection.execute('''SELECT owner_id,epoch,transition_id,target_id
            FROM user_profile_ownership_authority WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
        if not row:
            raise ValueError('profile authority unavailable')
        if connection.execute('''SELECT 1 FROM user_profile_ownership_aborts
            WHERE app_id=%s AND transition_id=%s''', (app_id, transition_id)).fetchone():
            raise ValueError('profile transition already aborted')
        if row == (owner_id, expected_epoch, transition_id, target_id):
            return {'owner_id': owner_id, 'epoch': expected_epoch, 'target_id': target_id,
                    'transition_id': str(transition_id), 'authorizes_cutover': False}
        if row != (owner_id, expected_epoch, None, None):
            raise ValueError('profile authority conflict')
        connection.execute('''UPDATE user_profile_ownership_authority SET transition_id=%s,target_id=%s
            WHERE app_id=%s''', (transition_id, target_id, app_id))
        return {'owner_id': owner_id, 'epoch': expected_epoch, 'target_id': target_id,
                'transition_id': str(transition_id), 'authorizes_cutover': False}


def _commit_verified(connection, app_id, owner_id, target_id, expected_epoch, transition_id,
                     destination_gate_epoch=None):
    """Commit a decision in a caller-owned transaction after fencing and verification.

    This private primitive does not itself check either database or open a gate.
    It must only be used by a controller holding the required owner fences.
    """
    _owner(owner_id)
    _owner(target_id)
    if owner_id == target_id or type(expected_epoch) is not int or not 0 <= expected_epoch < 2**63-1:
        raise ValueError('invalid profile transition')
    if destination_gate_epoch is not None and (type(destination_gate_epoch) is not int
            or not 0 <= destination_gate_epoch < 2**63-1):
        raise ValueError('invalid destination gate epoch')
    try:
        transition_id = UUID(str(transition_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('invalid profile transition') from None
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError('authority decision requires an existing transaction')
    row = connection.execute('''SELECT owner_id,epoch,transition_id,target_id
        FROM user_profile_ownership_authority WHERE app_id=%s FOR UPDATE''', (app_id,)).fetchone()
    decision = connection.execute('''SELECT source_owner,target_owner,source_epoch,destination_gate_epoch
        FROM user_profile_ownership_decisions WHERE app_id=%s AND transition_id=%s''',
        (app_id, transition_id)).fetchone()
    expected_decision = (owner_id, target_id, expected_epoch, destination_gate_epoch)
    if decision is not None:
        if decision != expected_decision or row != (target_id, expected_epoch+1, None, None):
            raise ValueError('profile authority decision conflict')
        return {'owner_id': target_id, 'epoch': expected_epoch+1, 'replayed': True}
    if row != (owner_id, expected_epoch, transition_id, target_id):
        raise ValueError('profile authority conflict')
    connection.execute('''INSERT INTO user_profile_ownership_decisions
        (app_id,transition_id,source_owner,target_owner,source_epoch,destination_gate_epoch)
        VALUES (%s,%s,%s,%s,%s,%s)''',
        (app_id,transition_id,owner_id,target_id,expected_epoch,destination_gate_epoch))
    connection.execute('''UPDATE user_profile_ownership_authority
        SET owner_id=%s,epoch=epoch+1,transition_id=NULL,target_id=NULL WHERE app_id=%s''',
        (target_id,app_id))
    return {'owner_id': target_id, 'epoch': expected_epoch+1, 'replayed': False}
