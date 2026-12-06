"""Atomically publish a verified Profile owner route in a protected directory.

All writers must use this operation's lock. The authority and service
processes must enforce owner leases; a route file alone is not an owner fence.
"""
import fcntl
import json
import os
from pathlib import Path
import tempfile

import psycopg

from services.common.migrate import verify_migrations
from services.common.register import _id
from services.user_profile.ownership_authority import lease, require_storage
from services.user_profile.storage_routes import _object_without_duplicates, load_storage_routes


def publish(authority_dsn, target_dsn, path, app_id, owner_id, expected_epoch, transition_id,
            *, expected_target_identity=None):
    _id(app_id, 'app_id')
    path = Path(path)
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority, \
         psycopg.connect(target_dsn, autocommit=True, connect_timeout=5) as target:
        verify_migrations(authority, 'user-profile')
        verify_migrations(target, 'user-profile')
        if expected_target_identity is not None:
            from services.user_profile.transfer_copy import _storage_identity
            if _storage_identity(target) != expected_target_identity:
                raise ValueError('profile owner storage identity changed')
        with lease(authority, app_id, owner_id) as current:
            from services.user_profile.transfer_copy import _storage_identity
            require_storage(authority, owner_id, _storage_identity(target))
            if current['epoch'] != expected_epoch + 1:
                raise ValueError('profile owner epoch changed')
            decision = authority.execute('''SELECT target_owner,source_epoch,destination_gate_epoch
                FROM user_profile_ownership_decisions WHERE app_id=%s AND transition_id=%s''',
                (app_id, transition_id)).fetchone()
            if not decision or decision[:2] != (owner_id, expected_epoch) or decision[2] is None:
                raise ValueError('verified profile decision unavailable')
            gate = target.execute('SELECT closed,epoch FROM user_profile_transfer_gates WHERE app_id=%s',
                                  (app_id,)).fetchone()
            if gate != (False, decision[2]+1):
                raise ValueError('target profile gate is unavailable')
            lock_path = path.parent / '.profile-routes.lock'
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            temporary = None
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                load_storage_routes(authority_dsn, path)
                data = json.loads(path.read_bytes(), object_pairs_hook=_object_without_duplicates)
                data[app_id] = {'owner_id':owner_id, 'dsn':target_dsn}
                payload = (json.dumps(data, ensure_ascii=True, sort_keys=True) + '\n').encode()
                fd, temporary = tempfile.mkstemp(prefix='.profile-routes-', dir=path.parent)
                with os.fdopen(fd, 'wb') as output:
                    output.write(payload)
                    output.flush()
                    os.fsync(output.fileno())
                load_storage_routes(authority_dsn, temporary)
                authority.execute('SELECT 1')
                os.replace(temporary, path)
                temporary = None
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if temporary is not None:
                    os.unlink(temporary)
                os.close(lock_fd)
            return {'owner_id':owner_id, 'epoch':current['epoch']}
