"""Register one trusted Profile owner-to-storage binding in the authority."""
import argparse
import json

import psycopg

from services.common.migrate import verify_migrations
from services.user_profile.ownership_authority import bind_storage
from services.user_profile.transfer_bindings import load_bindings
from services.user_profile.transfer_copy import _storage_identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bindings_file')
    parser.add_argument('owner_id')
    args = parser.parse_args()
    try:
        bindings = load_bindings(args.bindings_file)
        dsn = bindings._owners.get(args.owner_id)
        if dsn is None:
            raise ValueError('owner unavailable')
        with psycopg.connect(bindings._authority, autocommit=True, connect_timeout=5) as authority, \
             psycopg.connect(dsn, autocommit=True, connect_timeout=5) as storage:
            verify_migrations(authority, 'user-profile')
            verify_migrations(storage, 'user-profile')
            result = bind_storage(authority, args.owner_id, _storage_identity(storage))
        print(json.dumps(result, sort_keys=True))
    except (ValueError, psycopg.Error, OSError):
        raise SystemExit('Profile owner binding unavailable or conflicting') from None


if __name__ == '__main__':
    main()
