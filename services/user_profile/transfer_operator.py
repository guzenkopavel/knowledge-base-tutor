"""Experimental operator steps for a fenced Profile owner transition."""
import argparse
import json
import os
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict

from services.common.register import _id
from services.user_profile.authority_config import authority_enforced
from services.user_profile.storage_routes import AuthorityStorageRoutes, load_storage_routes
from services.user_profile.transfer_bindings import load_bindings
from services.user_profile.transfer_copy import _endpoint, _storage_identity


def _validate_environment(bindings, source, target):
    if not authority_enforced():
        raise ValueError('authority enforcement required')
    route_path = os.environ.get('PROFILE_DATABASE_ROUTES_FILE')
    if not route_path:
        raise ValueError('authority routes required')
    authority_dsn = os.environ.get('DATABASE_URL', '')
    routes = load_storage_routes(authority_dsn, route_path)
    if not isinstance(routes, AuthorityStorageRoutes):
        raise ValueError('authority routes required')
    bindings._pair(source, target)
    for owner in (source, target):
        if owner not in routes._endpoints or conninfo_to_dict(routes._endpoints[owner]) != conninfo_to_dict(bindings._owners[owner]):
            raise ValueError('profile owner routing conflict')
    with psycopg.connect(authority_dsn, autocommit=True, connect_timeout=5) as actual, \
         psycopg.connect(bindings._authority, autocommit=True, connect_timeout=5) as declared:
        if _endpoint(actual) != _endpoint(declared) or _storage_identity(actual) != _storage_identity(declared):
            raise ValueError('profile authority routing conflict')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('reserve', 'copy', 'commit', 'recover', 'abort'))
    parser.add_argument('bindings', type=Path)
    parser.add_argument('app')
    parser.add_argument('source')
    parser.add_argument('target')
    parser.add_argument('epoch', type=int)
    parser.add_argument('transition', type=UUID)
    parser.add_argument('--replace-existing', action='store_true')
    args = parser.parse_args()
    try:
        _id(args.app, 'app_id')
        if args.epoch < 0 or (args.replace_existing and args.operation != 'copy'):
            raise ValueError('invalid transfer operation')
        bindings = load_bindings(args.bindings)
        _validate_environment(bindings, args.source, args.target)
        parameters = (args.app, args.source, args.target, args.epoch, args.transition)
        if args.operation == 'reserve':
            result = bindings.reserve_and_close(*parameters)
        elif args.operation == 'copy':
            result = bindings.copy(*parameters, replace_existing=args.replace_existing)
        elif args.operation == 'commit':
            result = bindings.commit(*parameters)
        elif args.operation == 'recover':
            result = bindings.recover_authority_routes(*parameters)
        else:
            result = bindings.abort(*parameters)
        print(json.dumps(result, sort_keys=True))
    except (ValueError, psycopg.Error, OSError):
        raise SystemExit('Profile transfer operation unavailable or conflicting') from None


if __name__ == '__main__':
    main()
