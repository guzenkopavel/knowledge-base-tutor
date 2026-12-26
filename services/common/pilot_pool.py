"""Opt-in connection reuse for the local stand. No shared SQL or actor state."""

import atexit
import os
from threading import Lock

_pools = {}
_lock = Lock()
_owner_pid = os.getpid()


def close_pool(dsn):
    """Close this process's pool for one database, if it exists."""
    if os.getpid() != _owner_pid:
        return
    with _lock:
        pool = _pools.pop(dsn, None)
    if pool is not None:
        pool.close()


def close_pools():
    """Close only the pools created by this process, before interpreter teardown."""
    if os.getpid() != _owner_pid:
        return
    with _lock:
        pools = list(_pools.values())
        _pools.clear()
    for pool in pools:
        pool.close()


atexit.register(close_pools)


def connection(dsn, timeout):
    from psycopg_pool import ConnectionPool

    with _lock:
        pool = _pools.get(dsn)
        if pool is None:
            pool = ConnectionPool(
                dsn,
                min_size=1,
                max_size=8,
                timeout=timeout,
                kwargs={"connect_timeout": timeout},
                check=ConnectionPool.check_connection,
                open=True,
            )
            _pools[dsn] = pool
    return pool.connection()
