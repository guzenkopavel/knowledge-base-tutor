"""Opt-in connection reuse for the local stand. No shared SQL or actor state."""

from threading import Lock

_pools = {}
_lock = Lock()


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
