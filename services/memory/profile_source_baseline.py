"""Obtain a scoped owner version before committing a conversation source."""
import os

from services.memory.policies import lock_authorized_session
from services.memory.profile_mutation_client import MutationUnavailable, version
from services.memory.scope import lock_current_identity


def _read_timeout():
    # Local integration pilots can wait longer on heavily loaded hosts. Keep
    # the existing interactive bound by default, also for invalid overrides.
    try:
        seconds = float(os.getenv("MEMORY_PROFILE_BASELINE_TIMEOUT", "1"))
    except ValueError:
        return 1.0
    return seconds if 0 < seconds <= 10 else 1.0


def before_event(connection, identity, session_id, event):
    """Return a causal baseline, or None when profile extraction is unavailable.

    Network I/O occurs only after the authorization transaction ends. A later
    source write rechecks the identity and scope before recording this value.
    This does not authorize extraction by itself.
    """
    meta, data = event['meta'], event['data']
    settings = identity.config.get('profile_extraction')
    if (identity.config.get('profile_integration') is not True or not isinstance(settings, dict)
            or settings.get('enabled') is not True or meta['role'] != 'user'
            or data['kind'] != 'message' or data['stage'] != 'final_input'):
        return None
    with connection.transaction():
        lock_current_identity(connection, identity)
        tenant, user = lock_authorized_session(connection, identity, session_id)[:2]
        scope = (identity.app_id,tenant,user,identity.config_revision)
        cached = connection.execute('''SELECT owner_version FROM memory_profile_owner_version_cache
          WHERE (app_id,tenant_id,user_id,config_revision)=(%s,%s,%s,%s)''',scope).fetchone()
    try:
        # The conversation write remains useful while the optional profile
        # owner is unavailable. Bound its contribution to response latency.
        owner_version = version(identity.app_id, tenant, user, timeout=(0.5, _read_timeout()))
    except MutationUnavailable:
        return (*scope,cached[0]) if cached is not None else None
    # Store only an authenticated value and recheck that the same session and
    # configuration are still authorized after the network call. This cache
    # is never used as evidence that the owner's current version is unchanged.
    with connection.transaction():
        lock_current_identity(connection, identity)
        if lock_authorized_session(connection, identity, session_id)[:2] != (tenant,user):
            return None
        connection.execute('''INSERT INTO memory_profile_owner_version_cache
          (app_id,tenant_id,user_id,config_revision,owner_version) VALUES (%s,%s,%s,%s,%s)
          ON CONFLICT(app_id,tenant_id,user_id,config_revision) DO UPDATE SET owner_version=
            greatest(memory_profile_owner_version_cache.owner_version,excluded.owner_version)''',
            (*scope,owner_version))
    return (identity.app_id, tenant, user, identity.config_revision, owner_version)
