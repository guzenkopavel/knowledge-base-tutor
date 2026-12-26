"""HTTP bootstrap shared by the independent Python service processes."""
import os
from contextlib import ExitStack, asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from services.common.http_auth import install_error_handler, require_permission
from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import verify_migrations


def open_profile_connection(database_url, app_id):
    """Open a connection bound to an app's selected Profile owner."""
    import psycopg
    from services.user_profile.request_gate import try_shared
    connection = psycopg.connect(database_url, connect_timeout=5)
    try:
        connection.autocommit = True
        verify_migrations(connection, 'user-profile')
        if connection.execute("SELECT current_setting('track_commit_timestamp')").fetchone()[0] != 'on':
            raise psycopg.OperationalError('profile commit clock unavailable')
        if not try_shared(connection, app_id):
            raise psycopg.OperationalError('profile application is unavailable')
        connection.autocommit = False
        return connection
    except BaseException:
        connection.close()
        raise


def create_app():
    import psycopg
    service = os.environ["COMPANION_SERVICE"]
    if service not in ("memory", "user-profile"):
        raise ValueError("unsupported Python service")
    database_url = os.environ.get("DATABASE_URL", "")
    def connect():
        return psycopg.connect(database_url, connect_timeout=5)
    def pool_size(name):
        size = int(os.environ.get(name, "0"))
        if not 0 <= size <= 32:
            raise ValueError(f"{name} must be between 0 and 32")
        return size

    read_slots = pool_size("MEMORY_READ_POOL_SIZE" if service == "memory" else "PROFILE_CREDENTIAL_POOL_SIZE")
    turn_slots = pool_size("MEMORY_COURSE_POOL_SIZE") if service == "memory" else 0

    @asynccontextmanager
    async def pool_lifespan(app):
        if not (read_slots or turn_slots):
            yield
            return
        from psycopg_pool import ConnectionPool
        with ExitStack() as stack:
            def connector(slots):
                pool = stack.enter_context(ConnectionPool(
                    database_url, min_size=min(3, slots), max_size=slots,
                    timeout=1, open=False, kwargs={"connect_timeout": 5}))
                return pool.connection

            if read_slots:
                # Fresh SQL on every request. Never pool Profile owner gates,
                # session locks, writes or external calls on this path.
                read = connector(read_slots)
                stack.callback(setattr, app.state, 'credential_registry', app.state.credential_registry)
                app.state.credential_registry = PostgresCredentialRegistry(read)
                if service == "memory":
                    app.state.address_connect = read
                    stack.callback(delattr, app.state, 'address_connect')
                    if turn_slots:
                        app.state.evidence_connect = read
                        stack.callback(delattr, app.state, 'evidence_connect')
            if turn_slots:
                # A turn may call Profile, which can call Memory for evidence.
                # Never occupy a credential/evidence slot across that round trip.
                app.state.course_turn_connect = connector(turn_slots)
                stack.callback(delattr, app.state, 'course_turn_connect')
            yield

    @asynccontextmanager
    async def lifespan(app):
        app.state.memory_wakeup = None
        if service == 'memory':
            from services.memory.engine_wakeup import Sender, enabled
            if enabled():
                try:
                    app.state.memory_wakeup = Sender(connect)
                except (RuntimeError, OSError):
                    pass  # Wakeups are optional; the outbox poll remains active.
        try:
            async with pool_lifespan(app):
                yield
        finally:
            sender = app.state.memory_wakeup
            app.state.memory_wakeup = None
            if sender is not None:
                sender.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.credential_registry = PostgresCredentialRegistry(connect)
    if service == "memory":
        from services.memory.http import router
        app.state.memory_connect = connect
        app.include_router(router)
    else:
        from services.user_profile.authority_config import authority_enforced
        from services.user_profile.http import router
        from services.user_profile.storage_routes import load_storage_routes
        enforced = authority_enforced()
        def profile_connector(app_id):
            snapshot = load_storage_routes(database_url, os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
            selected = snapshot.for_app(app_id)
            def selected_connection():
                from services.user_profile.worker_authority import check_storage
                connection = open_profile_connection(selected, app_id)
                try:
                    check_storage(connection, getattr(selected_connection, 'storage_identity', None))
                    connection.commit()
                    return connection
                except BaseException:
                    connection.close()
                    raise
            if enforced:
                selected_connection.owner_id = snapshot.owner_for_app(app_id, os.environ.get('PROFILE_DEFAULT_OWNER_ID', 'default'))
            return selected_connection
        app.state.profile_connector = profile_connector
        app.state.reuse_profile_view_gate = os.environ.get("PROFILE_REUSE_VIEW_GATE") == "1"
        if enforced:
            from contextlib import contextmanager
            from services.user_profile.ownership_authority import bound_storage, lease
            @contextmanager
            def authority_lease(app_id, selected_connection):
                with psycopg.connect(database_url, autocommit=True, connect_timeout=5) as authority:
                    with lease(authority, app_id, selected_connection.owner_id):
                        selected_connection.storage_identity = bound_storage(authority, selected_connection.owner_id)
                        yield
            app.state.profile_authority_lease = authority_lease
        app.include_router(router)
    install_error_handler(app, include_request_id=service == 'memory')

    @app.get("/health/live")
    def live():
        return {"status": "alive"}

    @app.get("/health/ready")
    def ready():
        try:
            with connect() as connection:
                verify_migrations(connection, service)
                if connection.execute("SELECT current_setting('track_commit_timestamp')").fetchone()[0] != 'on':
                    return JSONResponse(status_code=503, content={"status": "not_ready"})
            if service == 'user-profile':
                # Routes are reloaded for each operation. Check the same file
                # and authority on readiness so a broken reload cannot leave a
                # process advertising readiness while every request fails.
                load_storage_routes(database_url, os.environ.get('PROFILE_DATABASE_ROUTES_FILE'))
        except Exception:
            return JSONResponse(status_code=503, content={"status": "not_ready"})
        return {"status": "ready"}

    @app.get("/_internal/auth-check")
    def auth_check(identity=Depends(require_permission("service.diagnostics"))):
        return {"app_id": identity.app_id, "principal": identity.principal,
                "tenants": sorted(identity.tenants), "config_revision": identity.config_revision}
    @app.get("/_internal/scope-check")
    def scope_check(request: Request, user: str, persona: str = "mira", channel: str = "web", audience: str = "private",
                    identity=Depends(require_permission("service.diagnostics"))):
        from uuid import uuid4
        from services.common.subject_scope import SubjectNotAuthorized, resolve_subject
        from services.memory.scope import ContactNotAuthorized, resolve_contact
        try:
            with (connect() if service == 'memory' else request.state.profile_connect()) as connection:
                if service == "memory":
                    contact = resolve_contact(connection, identity, user=user, persona=persona,
                                              channel=channel, audience=audience)
                    tenant, relation = contact.tenant_id, contact.relation_id
                else:
                    tenant, relation = resolve_subject(connection, identity, user, "service.diagnostics"), None
        except (SubjectNotAuthorized, ContactNotAuthorized):
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "Scope denied",
                                                       "request_id": str(uuid4())}) from None
        return {"app_id": identity.app_id, "tenant": tenant, "user": user, "relation": relation,
                "memory_mode": identity.config.get("memory_mode"), "max_jobs": identity.config.get("max_jobs")}
    return app
