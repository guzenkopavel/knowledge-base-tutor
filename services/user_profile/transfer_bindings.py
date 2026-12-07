"""Validated operator-supplied owner bindings for internal Profile transfer.

The file is trusted and contains secrets. It must be managed alongside the
deployment configuration. These bindings do not establish global fencing or
prove that all clients enforce authority leases.
"""
import json
from pathlib import Path
from types import MappingProxyType

from psycopg.conninfo import conninfo_to_dict

from services.user_profile.ownership_authority import _owner
from services.user_profile.storage_routes import _object_without_duplicates, _validate_dsn


def _explicit_dsn(value):
    dsn = _validate_dsn(value)
    parts = conninfo_to_dict(dsn)
    if (any(not parts.get(key) for key in ('host', 'port', 'dbname', 'user'))
            or 'service' in parts or 'hostaddr' in parts
            or ',' in parts['host'] or ',' in parts['port']
            or not parts['port'].isascii() or not parts['port'].isdigit()
            or not 1 <= int(parts['port']) <= 65535):
        raise ValueError('invalid explicit database endpoint')
    return dsn, (parts['host'].lower(), int(parts['port']), parts['dbname'])


def load_bindings(path):
    """Read one immutable, fully validated snapshot without exposing secrets."""
    try:
        with Path(path).open('rb') as source:
            raw = source.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError('bindings too large')
        config = json.loads(raw, object_pairs_hook=_object_without_duplicates)
        if not isinstance(config, dict) or set(config) != {'authority_dsn', 'owners'}:
            raise ValueError('invalid bindings')
        authority, _ = _explicit_dsn(config['authority_dsn'])
        owners = config['owners']
        if not isinstance(owners, dict) or not owners:
            raise ValueError('invalid owners')
        checked = {}
        identities = set()
        for name, dsn in owners.items():
            _owner(name)
            checked[name], identity = _explicit_dsn(dsn)
            if identity in identities:
                raise ValueError('duplicate owner')
            identities.add(identity)
        return TransferBindings(authority, checked)
    except (OSError, ValueError, TypeError, UnicodeError):
        raise ValueError('profile transfer bindings unavailable or invalid') from None


class TransferBindings:
    def __init__(self, authority, owners):
        self._authority = authority
        self._owners = MappingProxyType(dict(owners))

    def _pair(self, source, target):
        if source == target or source not in self._owners or target not in self._owners:
            raise ValueError('profile transfer owner unavailable')
        return self._owners[source], self._owners[target]

    def _check_storage(self, owners):
        import psycopg
        from services.common.migrate import verify_migrations
        from services.user_profile.ownership_authority import require_storage
        from services.user_profile.transfer_copy import _storage_identity
        checked = {}
        with psycopg.connect(self._authority, autocommit=True, connect_timeout=5) as authority:
            verify_migrations(authority, 'user-profile')
            for name in owners:
                with psycopg.connect(self._owners[name], autocommit=True, connect_timeout=5) as db:
                    checked[name] = _storage_identity(db)
                    require_storage(authority, name, checked[name])
        return checked

    def reserve_and_close(self, app, source, target, epoch, transition):
        import psycopg
        from services.user_profile.transfer_copy import _endpoint, _storage_identity
        from services.user_profile.transfer_controller import reserve_and_close_source
        source_dsn, target_dsn = self._pair(source, target)
        # Check before reserving or closing: configuration names can be aliases.
        # This is a point-in-time check, not a durable database identity.
        with psycopg.connect(source_dsn, autocommit=True, connect_timeout=5) as left:
            with psycopg.connect(target_dsn, autocommit=True, connect_timeout=5) as right:
                left_endpoint, right_endpoint = _endpoint(left), _endpoint(right)
                left_identity, right_identity = _storage_identity(left), _storage_identity(right)
        if (not left_endpoint[0] or not right_endpoint[0]
                or not left_endpoint[1] or not right_endpoint[1]):
            raise ValueError('profile transfer database endpoint unavailable')
        if left_endpoint == right_endpoint or left_identity == right_identity:
            raise ValueError('profile transfer owners resolve to same database')
        checked = self._check_storage((source,target))
        return reserve_and_close_source(self._authority, source_dsn, app, source, target, epoch, transition,
                                        expected_source_identity=checked[source])

    def copy(self, app, source, target, epoch, transition, *, replace_existing=False):
        from services.user_profile.transfer_controller import copy_reserved_source
        source_dsn, target_dsn = self._pair(source, target)
        checked = self._check_storage((source,target))
        return copy_reserved_source(self._authority, source_dsn, target_dsn, app, source, target,
                                    epoch, transition, replace_existing=replace_existing,
                                    expected_identities=(checked[source],checked[target]))

    def commit(self, app, source, target, epoch, transition):
        from services.user_profile.transfer_controller import commit_closed_copy
        source_dsn, target_dsn = self._pair(source, target)
        checked = self._check_storage((source,target))
        return commit_closed_copy(self._authority, source_dsn, target_dsn, app, source, target, epoch, transition,
                                  expected_identities=(checked[source],checked[target]))

    def recover(self, routes_path, app, source, target, epoch, transition):
        from services.user_profile.transfer_controller import recover_committed
        _, target_dsn = self._pair(source, target)
        checked = self._check_storage((target,))
        return recover_committed(self._authority, target_dsn, routes_path, app, target, epoch, transition,
                                 expected_target_identity=checked[target])

    def recover_authority_routes(self, app, source, target, epoch, transition):
        """Open a committed owner; authority-backed readers need no file update."""
        from services.user_profile.transfer_controller import open_committed_target
        _, target_dsn = self._pair(source, target)
        checked = self._check_storage((target,))
        return open_committed_target(self._authority, target_dsn, app, target, epoch, transition,
                                     expected_target_identity=checked[target])

    def abort(self, app, source, target, epoch, transition):
        from services.user_profile.transfer_controller import abort_reserved
        source_dsn, _ = self._pair(source, target)
        checked = self._check_storage((source,))
        return abort_reserved(self._authority, source_dsn, app, source, target, epoch, transition,
                              expected_source_identity=checked[source])
