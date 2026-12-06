"""Recover committed profile timestamps after interrupted HTTP acknowledgements."""
import logging
import os
import signal
import time

import psycopg

from services.common.migrate import verify_migrations
from services.user_profile.commit_clock import CommitTimeUnavailable, capture_pending
from services.user_profile.storage_routes import load_storage_routes
from services.user_profile.worker_authority import check_storage, worker_lease
from services.user_profile.authority_config import authority_enforced


def main():
    enforced = authority_enforced()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stopping = False
    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        try:
            snapshot = load_storage_routes(os.environ.get('DATABASE_URL', ''), os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
            if enforced:
                with psycopg.connect(os.environ.get('DATABASE_URL', ''), connect_timeout=5) as authority:
                    apps = [row[0] for row in authority.execute('''SELECT app_id FROM user_profile_ownership_authority
                        WHERE transition_id IS NULL ORDER BY app_id''').fetchall()]
                owners = []
                for app in apps:
                    try:
                        owners.append((snapshot.for_app(app), app,
                                       snapshot.owner_for_app(app, os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))))
                    except ValueError:
                        logging.error('Profile commit-time application route unavailable; skipping')
            else:
                owners = [(dsn, None, None) for dsn in snapshot.databases()]
        except (psycopg.Error, OSError, ValueError):
            logging.error('Profile commit-time recovery unavailable; retrying')
            time.sleep(5)
            continue
        more = False
        for dsn, app, owner in owners:
            if stopping:
                break
            try:
                with worker_lease(os.environ.get('DATABASE_URL', ''), app, owner) as storage_id:
                    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
                        verify_migrations(connection, 'user-profile')
                        check_storage(connection, storage_id)
                        more = capture_pending(connection, application_id=app) == 256 or more
            except (psycopg.Error, OSError, ValueError, CommitTimeUnavailable):
                logging.error('Profile commit-time owner unavailable; retrying')
        if not more and not stopping:
            time.sleep(5)


if __name__ == '__main__':
    main()
