"""Operator-only registration in one service database.

Credentials are represented by SHA-256 digests; bearer tokens never enter this
process. Registration is additive: removal and credential revocation are explicit.
"""
import argparse
import json
import os
from pathlib import Path
import re

ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
DIGEST = re.compile(r"^[a-f0-9]{64}$")


def _id(value, field):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f"invalid {field}")
    return value


def _ids(value, field, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"invalid {field}")
    checked = [_id(item, field) for item in value]
    if len(checked) != len(set(checked)):
        raise ValueError(f"duplicate {field}")
    return sorted(checked)


def validate(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "app_id", "config_revision", "config", "tenants", "credential"
    }:
        raise ValueError("invalid registration fields")
    app = _id(manifest["app_id"], "app_id")
    revision = manifest["config_revision"]
    if type(revision) is not int or revision < 1 or revision > 2147483647:
        raise ValueError("invalid config_revision")
    config = manifest["config"]
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    tenants = _ids(manifest["tenants"], "tenants", nonempty=True)
    cred = manifest["credential"]
    if not isinstance(cred, dict) or set(cred) != {"sha256", "principal", "permissions", "tenants"}:
        raise ValueError("invalid credential fields")
    digest = cred["sha256"]
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("invalid credential digest")
    principal = _id(cred["principal"], "principal")
    permissions = _ids(cred["permissions"], "permissions")
    allowed = _ids(cred["tenants"], "credential tenants", nonempty=True)
    if not set(allowed).issubset(tenants):
        raise ValueError("credential tenant is not registered with application")
    return app, revision, config, tenants, bytes.fromhex(digest), principal, permissions, allowed


def register(connection, manifest, *, guard=True):
    """Apply one manifest atomically. Caller must not wrap in autocommit."""
    app, revision, config, tenants, digest, principal, permissions, allowed = validate(manifest)
    with connection.transaction():
        if guard:
            from services.user_profile.request_gate import guard_operator
            guard_operator(connection, app, allow_new=True)
        connection.execute(
            "INSERT INTO applications (app_id, config_revision, config) VALUES (%s,%s,%s::jsonb) "
            "ON CONFLICT (app_id) DO NOTHING", (app, revision, json.dumps(config, allow_nan=False)))
        old_revision, old_config = connection.execute(
            "SELECT config_revision, config FROM applications WHERE app_id=%s FOR UPDATE", (app,)).fetchone()
        if revision < old_revision or (revision == old_revision and old_config != config):
            raise ValueError("configuration revision conflict")
        if revision > old_revision:
            connection.execute("UPDATE applications SET config_revision=%s, config=%s::jsonb WHERE app_id=%s",
                               (revision, json.dumps(config, allow_nan=False), app))
        for tenant in tenants:
            connection.execute("INSERT INTO application_tenants VALUES (%s,%s) ON CONFLICT DO NOTHING", (app, tenant))
        inserted = connection.execute(
            "INSERT INTO credentials (credential_digest,app_id,principal,permissions) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (credential_digest) DO NOTHING RETURNING credential_digest",
            (digest, app, principal, permissions)).fetchone()
        if inserted:
            for tenant in allowed:
                connection.execute("INSERT INTO credential_tenants VALUES (%s,%s,%s)", (digest, app, tenant))
        else:
            row = connection.execute(
                "SELECT app_id, principal, permissions, revoked_at FROM credentials WHERE credential_digest=%s FOR UPDATE",
                (digest,)).fetchone()
            existing_tenants = [row[0] for row in connection.execute(
                "SELECT tenant_id FROM credential_tenants WHERE credential_digest=%s ORDER BY tenant_id", (digest,))]
            if row is None or row[0] != app or row[1] != principal or sorted(row[2]) != permissions or row[3] is not None or existing_tenants != allowed:
                raise ValueError("credential already registered with different binding or revoked")


def revoke(connection, digest, *, guard=True, revoked_at=None):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("invalid credential digest")
    with connection.transaction():
        existing = connection.execute('SELECT app_id FROM credentials WHERE credential_digest=%s',
                                      (bytes.fromhex(digest),)).fetchone()
        if existing is None:
            raise ValueError('unknown credential')
        if guard:
            from services.user_profile.request_gate import guard_operator
            guard_operator(connection, existing[0])
        result = connection.execute(
            "UPDATE credentials SET revoked_at=COALESCE(%s, revoked_at, now()) WHERE credential_digest=%s RETURNING app_id, revoked_at",
            (revoked_at, bytes.fromhex(digest))).fetchone()
        if result is None:
            raise ValueError("unknown credential")
        return result[1]


def _bootstrap_owner(manifest):
    """Create an initial owner; a remote owner is committed before authority."""
    import hashlib
    import psycopg
    from services.common.migrate import verify_migrations
    from services.user_profile.ownership_authority import bootstrap, bound_storage
    from services.user_profile.storage_routes import load_storage_routes
    from services.user_profile.transfer_copy import _endpoint, _storage_identity
    app = validate(manifest)[0]
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':'),
                                       ensure_ascii=False, allow_nan=False).encode()).digest()
    dsn = os.environ.get('DATABASE_URL', '')
    routes = load_storage_routes(dsn, os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
    owner = routes.owner_for_app(app, os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))
    with psycopg.connect(dsn, connect_timeout=5) as authority:
        with authority.transaction():
            verify_migrations(authority, 'user-profile')
            authority.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                              ('companion:user-profile:bootstrap:' + app,))
            if authority.execute('SELECT 1 FROM user_profile_ownership_authority WHERE app_id=%s',
                                 (app,)).fetchone():
                return False
            expected = bound_storage(authority, owner)
            with psycopg.connect(routes.for_app(app), connect_timeout=5) as storage:
                verify_migrations(storage, 'user-profile')
                if _storage_identity(storage) != expected:
                    raise ValueError('profile owner storage identity changed')
                colocated = (_endpoint(authority) == _endpoint(storage)
                             and _storage_identity(authority) == expected)
                if colocated:
                    register(authority, manifest)
                    bootstrap(authority, app, owner)
                    return True
                existing = storage.execute('SELECT 1 FROM applications WHERE app_id=%s', (app,)).fetchone()
                marker = storage.execute('SELECT manifest_hash FROM user_profile_bootstrap_markers WHERE app_id=%s',
                                         (app,)).fetchone()
                if existing and (not marker or bytes(marker[0]) != digest):
                    raise ValueError('remote profile bootstrap conflict')
                if not existing and marker:
                    raise ValueError('remote profile bootstrap conflict')
                # The authority transaction remains uncommitted until the
                # destination and its replay marker are durable.
                register(authority, manifest, guard=False)
                bootstrap(authority, app, owner)
                register(storage, manifest)
                storage.execute('''INSERT INTO user_profile_bootstrap_markers(app_id,manifest_hash)
                    VALUES (%s,%s) ON CONFLICT DO NOTHING''', (app,digest))
                storage.commit()
                return True


def _authority_operation(operation, data):
    """Update the registry under the current owner lease and local gate.

    For distinct databases, registration commits at the owner first; revocation
    commits at the authority first. An interrupted operation must be retried.
    """
    import psycopg
    from services.common.migrate import verify_migrations
    from services.user_profile.operator_authority import operator_connection
    from services.user_profile.ownership_authority import require_storage
    from services.user_profile.transfer_copy import _endpoint, _storage_identity
    dsn = os.environ.get('DATABASE_URL', '')
    if operation == 'register':
        app = validate(data)[0]
        if _bootstrap_owner(data):
            return
    else:
        if not isinstance(data, str) or not DIGEST.fullmatch(data):
            raise ValueError('invalid credential digest')
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as authority:
            verify_migrations(authority, 'user-profile')
            row = authority.execute('SELECT app_id FROM credentials WHERE credential_digest=%s',
                                    (bytes.fromhex(data),)).fetchone()
            if not row:
                raise ValueError('unknown credential')
            app = row[0]
    with operator_connection(app) as owner:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as authority:
            verify_migrations(authority, 'user-profile')
            colocated = (_endpoint(owner) == _endpoint(authority)
                         and _storage_identity(owner) == _storage_identity(authority))
            if colocated:
                if operation == 'register':
                    register(owner, data)
                else:
                    revoke(owner, data)
                return
            with authority.transaction():
                authority.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                                  ('companion:user-profile:registry:' + app,))
                row = authority.execute('''SELECT owner_id,transition_id FROM user_profile_ownership_authority
                    WHERE app_id=%s FOR SHARE''', (app,)).fetchone()
                if not row or row[1] is not None:
                    raise ValueError('profile authority unavailable')
                require_storage(authority, row[0], _storage_identity(owner))
                # The authority is the identity registry. Its local profile gate
                # may be closed after cutover; the authority row above fences it.
                if operation == 'register':
                    register(authority, data, guard=False)
                    register(owner, data)
                    owner.commit()
                else:
                    revoked_at = revoke(authority, data, guard=False)
                    revoke(owner, data, revoked_at=revoked_at)
            # A failure here leaves revocation enforced centrally; retry applies
            # the same idempotent update at the owner.


def _commit_profile_owner(connection):
    connection.commit()


def _static_profile_operation(operation, data):
    """Maintain the central registry and configured owner without transfer.

    Separate commits are ordered to keep authentication fail-closed: a new
    credential reaches the owner first; a revocation reaches the registry
    first. Retrying the same operation completes an interrupted update.
    """
    import psycopg
    from services.common.migrate import verify_migrations
    from services.user_profile.storage_routes import load_storage_routes
    from services.user_profile.transfer_copy import _endpoint, _storage_identity
    authority_dsn = os.environ.get('DATABASE_URL', '')
    with psycopg.connect(authority_dsn, connect_timeout=5) as authority:
        verify_migrations(authority, 'user-profile')
        if operation == 'register':
            app = validate(data)[0]
        else:
            if not isinstance(data, str) or not DIGEST.fullmatch(data):
                raise ValueError('invalid credential digest')
            row = authority.execute('SELECT app_id FROM credentials WHERE credential_digest=%s',
                                    (bytes.fromhex(data),)).fetchone()
            if not row:
                raise ValueError('unknown credential')
            app = row[0]
        authority.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                          ('companion:user-profile:registry:' + app,))
        routes = load_storage_routes(authority_dsn, os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
        with psycopg.connect(routes.for_app(app), connect_timeout=5) as owner:
            verify_migrations(owner, 'user-profile')
            if _endpoint(authority) == _endpoint(owner) and _storage_identity(authority) == _storage_identity(owner):
                (register if operation == 'register' else revoke)(authority, data)
                return
            # Both local gates must be open. A static route does not
            # establish a global lease and cannot authorize a transfer.
            from services.user_profile.request_gate import guard_operator
            guard_operator(authority, app, allow_new=operation == 'register')
            guard_operator(owner, app, allow_new=operation == 'register')
            if operation == 'register':
                # Validate and stage centrally before committing the owner;
                # the new credential is invisible until the final commit.
                register(authority, data)
                register(owner, data)
                _commit_profile_owner(owner)
            else:
                revoked_at = revoke(authority, data)
                authority.commit()
                revoke(owner, data, revoked_at=revoked_at)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["register", "revoke"])
    parser.add_argument("file", type=Path, help="manifest JSON or file containing digest to revoke")
    args = parser.parse_args()
    from services.user_profile.authority_config import authority_enforced
    if authority_enforced():
        import psycopg
        try:
            data = (json.loads(args.file.read_text(encoding='utf-8')) if args.operation == 'register'
                    else args.file.read_text(encoding='utf-8').strip())
            _authority_operation(args.operation, data)
        except (ValueError, psycopg.Error, OSError):
            raise SystemExit('Profile credential operation unavailable') from None
        print('registration applied' if args.operation == 'register' else 'credential revoked')
        return
    import psycopg
    dsn = os.environ.get("DATABASE_URL", "")
    with psycopg.connect(dsn) as connection:
        database = connection.execute('SELECT current_database()').fetchone()[0]
        declared = os.environ.get('COMPANION_SERVICE', '')
        if database == 'companion_user_profile':
            if declared not in ('', 'user-profile'):
                raise SystemExit('Profile credential operation unavailable')
            try:
                data = (json.loads(args.file.read_text(encoding='utf-8')) if args.operation == 'register'
                        else args.file.read_text(encoding='utf-8').strip())
                _static_profile_operation(args.operation, data)
            except (ValueError, psycopg.Error, OSError):
                raise SystemExit('Profile credential operation unavailable') from None
        elif declared == 'user-profile':
            raise SystemExit('Profile credential operation unavailable')
        elif args.operation == "register":
            register(connection, json.loads(args.file.read_text(encoding="utf-8")))
        else:
            revoke(connection, args.file.read_text(encoding="utf-8").strip())
    print("registration applied" if args.operation == "register" else "credential revoked")


if __name__ == "__main__":
    main()
