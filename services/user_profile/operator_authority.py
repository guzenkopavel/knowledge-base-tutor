"""Select and fence an application owner for operator CLI transactions."""
from contextlib import contextmanager
import os

import psycopg

from services.common.migrate import verify_migrations
from services.user_profile.storage_routes import load_storage_routes
from services.user_profile.worker_authority import check_storage, worker_lease
from services.user_profile.authority_config import authority_enforced


@contextmanager
def operator_connection(app_id):
    authority_dsn = os.environ.get('DATABASE_URL', '')
    snapshot = load_storage_routes(authority_dsn, os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
    dsn = snapshot.for_app(app_id)
    if not authority_enforced():
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            verify_migrations(connection, 'user-profile')
            yield connection
        return
    owner = snapshot.owner_for_app(app_id, os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))
    with worker_lease(authority_dsn, app_id, owner) as storage_id:
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            verify_migrations(connection, 'user-profile')
            check_storage(connection, storage_id)
            yield connection
