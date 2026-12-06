"""Immutable per-application storage routing snapshots.

The route file contains credentials. Its errors must never include file contents
or the database addresses. A snapshot is selected once per request or worker
iteration, so a subsequent file replacement cannot change an in-flight choice.
This module does not authorize a transfer or open a closed application.
"""
import json
import os
from pathlib import Path
from types import MappingProxyType

from psycopg.conninfo import conninfo_to_dict


class InvalidStorageRoutes(ValueError):
    pass


def _object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidStorageRoutes('duplicate storage route')
        result[key] = value
    return result


def _validate_dsn(value):
    if not isinstance(value, str) or not value or len(value) > 8192 or '\x00' in value:
        raise InvalidStorageRoutes('invalid storage connection')
    try:
        conninfo_to_dict(value)
    except Exception:
        raise InvalidStorageRoutes('invalid storage connection') from None
    return value


class StorageRoutes:
    def __init__(self, default_dsn, routes, owners=None):
        # Empty conninfo is valid for the default: libpq then uses PG* env vars.
        self._default = _validate_dsn(default_dsn) if default_dsn else ''
        self._routes = MappingProxyType(dict(routes))
        self._owners = MappingProxyType(dict(owners or {}))

    def for_app(self, app_id):
        return self._routes.get(app_id, self._default)

    def owner_for_app(self, app_id, default_owner):
        # Legacy string routes carry no owner identity and cannot be used with
        # authority enforcement: guessing an owner would defeat the fence.
        if app_id in self._routes and app_id not in self._owners:
            raise InvalidStorageRoutes('storage route has no owner identifier')
        return self._owners.get(app_id, default_owner)

    def group(self, app_tenant_routes):
        """Partition credentials by owner without mixing apps across stores."""
        groups = {}
        for (app, tenant), token in app_tenant_routes.items():
            groups.setdefault(self.for_app(app), {})[(app, tenant)] = token
        return groups

    def databases(self):
        return frozenset((self._default, *self._routes.values()))


class AuthorityStorageRoutes(StorageRoutes):
    """A request-local authority snapshot resolved through static owner endpoints."""
    def __init__(self, owners, current, default_owner):
        self._endpoints = MappingProxyType(dict(owners))
        self._current = MappingProxyType(dict(current))
        self._default_owner = default_owner

    def owner_for_app(self, app_id, default_owner):
        if default_owner != self._default_owner:
            raise InvalidStorageRoutes('inconsistent default storage owner')
        owner = self._current.get(app_id, self._default_owner)
        if owner not in self._endpoints:
            raise InvalidStorageRoutes('storage owner endpoint unavailable')
        return owner

    def for_app(self, app_id):
        return self._endpoints[self.owner_for_app(app_id, self._default_owner)]

    def databases(self):
        return frozenset(self._endpoints.values())


def load_storage_routes(default_dsn, path=None):
    if path is None:
        return StorageRoutes(default_dsn, {})
    try:
        with Path(path).open('rb') as source:
            raw = source.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise InvalidStorageRoutes('storage route file too large')
        value = json.loads(raw, object_pairs_hook=_object_without_duplicates)
    except InvalidStorageRoutes:
        raise
    except (OSError, ValueError, UnicodeError):
        raise InvalidStorageRoutes('storage route file unavailable or invalid') from None
    if not isinstance(value, dict):
        raise InvalidStorageRoutes('invalid storage routes')
    if '$owners' in value:
        return _load_authority_routes(default_dsn, value)
    routes = {}
    owners = {}
    for app, dsn in value.items():
        if not isinstance(app, str) or not app or len(app) > 512 or '\x00' in app:
            raise InvalidStorageRoutes('invalid storage route application')
        if isinstance(dsn, dict):
            if set(dsn) != {'owner_id', 'dsn'}:
                raise InvalidStorageRoutes('invalid storage route')
            from services.user_profile.ownership_authority import _owner
            try:
                owners[app] = _owner(dsn['owner_id'])
            except ValueError:
                raise InvalidStorageRoutes('invalid storage route owner') from None
            dsn = dsn['dsn']
        routes[app] = _validate_dsn(dsn)
    return StorageRoutes(default_dsn, routes, owners)


def _load_authority_routes(authority_dsn, config):
    import psycopg
    from services.user_profile.authority_config import authority_enforced
    from services.user_profile.ownership_authority import _owner
    try:
        if set(config) != {'$owners'} or not authority_enforced():
            raise InvalidStorageRoutes('authority storage routing requires enforcement')
        endpoints = config['$owners']
        if not isinstance(endpoints, dict) or not endpoints:
            raise InvalidStorageRoutes('invalid storage owners')
        checked = {_owner(owner): _validate_dsn(dsn) for owner, dsn in endpoints.items()}
        default_owner = _owner(os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))
        if default_owner not in checked:
            raise InvalidStorageRoutes('default storage owner unavailable')
        with psycopg.connect(authority_dsn, connect_timeout=5) as authority:
            current = dict(authority.execute('SELECT app_id,owner_id FROM user_profile_ownership_authority').fetchall())
        return AuthorityStorageRoutes(checked, current, default_owner)
    except (psycopg.Error, ValueError, TypeError):
        raise InvalidStorageRoutes('authority storage routes unavailable or invalid') from None
