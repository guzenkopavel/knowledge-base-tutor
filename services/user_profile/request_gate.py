"""Advisory request gate, one lock namespace per application.

This gate alone is not a migration fence: loss of the lock session, workers,
and operator writes must also be handled before cutover can be authorized.
"""
from contextlib import contextmanager


def _available(row):
    if row is None or row[0]:
        return False
    if row[1]:
        from services.user_profile.authority_config import authority_enforced
        return authority_enforced()
    return True


def try_shared(connection, app_id):
    acquired = connection.execute("SELECT pg_try_advisory_lock_shared(hashtextextended(%s, 0))",
                                  ('companion:user-profile:request:' + app_id,)).fetchone()[0]
    if not acquired:
        return False
    try:
        row = connection.execute('SELECT closed,requires_authority FROM user_profile_transfer_gates WHERE app_id=%s FOR SHARE', (app_id,)).fetchone()
        if not _available(row):
            release_shared(connection, app_id)
            return False
        return True
    except BaseException:
        # A failed SQL transaction cannot execute an unlock. Closing the
        # session also releases the advisory lock before callers retry.
        connection.close()
        raise


def try_transaction_shared(connection, app_id):
    acquired = connection.execute("SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                                  ('companion:user-profile:request:' + app_id,)).fetchone()[0]
    if not acquired:
        return False
    row = connection.execute('SELECT closed,requires_authority FROM user_profile_transfer_gates WHERE app_id=%s FOR SHARE', (app_id,)).fetchone()
    return _available(row)


def close_for_transfer(connection, app_id, transition_id=None):
    """Persistently close an idle app; this alone does not authorize cutover."""
    if not connection.autocommit:
        raise ValueError('gate control requires autocommit')
    with connection.transaction():
        acquired = connection.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                                      ('companion:user-profile:request:' + app_id,)).fetchone()[0]
        if not acquired:
            return False
        row = connection.execute('''UPDATE user_profile_transfer_gates SET closed=true, epoch=epoch+1, closure_transition=%s,
            requires_authority=requires_authority OR %s
            WHERE app_id=%s AND NOT closed AND epoch<9223372036854775807 RETURNING epoch''',
            (transition_id, transition_id is not None, app_id)).fetchone()
        if row is None:
            raise ValueError('application unavailable or already closed')
        return True


def guard_operator(connection, app_id, *, allow_new=False):
    """Hold the app gate for an operator transaction in the Profile database."""
    if connection.execute('SELECT current_database()').fetchone()[0] != 'companion_user_profile':
        return
    acquired = connection.execute("SELECT pg_try_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                                  ('companion:user-profile:request:' + app_id,)).fetchone()[0]
    if not acquired:
        raise ValueError('profile application is unavailable')
    row = connection.execute('SELECT closed,requires_authority FROM user_profile_transfer_gates WHERE app_id=%s FOR SHARE', (app_id,)).fetchone()
    if row is None:
        exists = connection.execute('SELECT 1 FROM applications WHERE app_id=%s', (app_id,)).fetchone()
        if not allow_new or exists:
            raise ValueError('profile application is unavailable')
    elif not _available(row):
        raise ValueError('profile application is unavailable')


def try_exclusive(connection, app_id):
    """Test-only primitive; an exclusive lock is not cutover authorization."""
    return connection.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                              ('companion:user-profile:request:' + app_id,)).fetchone()[0]


def release_shared(connection, app_id):
    released = connection.execute("SELECT pg_advisory_unlock_shared(hashtextextended(%s, 0))",
                                  ('companion:user-profile:request:' + app_id,)).fetchone()[0]
    if not released:
        raise RuntimeError('profile request gate not held')


@contextmanager
def shared(connection, app_id):
    acquired = try_shared(connection, app_id)
    try:
        yield acquired
    finally:
        if acquired:
            release_shared(connection, app_id)
