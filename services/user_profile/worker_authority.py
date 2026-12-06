"""Route worker attempts and optionally hold the central owner lease."""
from contextlib import contextmanager
import logging

import psycopg

from services.user_profile.ownership_authority import bound_storage, lease


def groups(snapshot, routes, enforced, default_owner):
    if not enforced:
        return [(dsn, selected, None, None) for dsn, selected in snapshot.group(routes).items()]
    apps = {}
    for (app, tenant), token in routes.items():
        apps.setdefault(app, {})[(app, tenant)] = token
    resolved = []
    for app, selected in apps.items():
        try:
            resolved.append((snapshot.for_app(app), selected, app, snapshot.owner_for_app(app, default_owner)))
        except ValueError:
            logging.error('Profile worker application route unavailable; skipping')
    return resolved


@contextmanager
def worker_lease(authority_dsn, app_id, owner_id):
    if app_id is None:
        yield None
        return
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as authority:
        with lease(authority, app_id, owner_id):
            yield bound_storage(authority, owner_id)


def check_storage(connection, expected):
    if expected is not None:
        from services.user_profile.transfer_copy import _storage_identity
        if _storage_identity(connection) != expected:
            raise ValueError('profile owner storage identity changed')
