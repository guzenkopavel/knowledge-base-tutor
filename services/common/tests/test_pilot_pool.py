import asyncio

from services.common import pilot_pool


class Pool:
    def __init__(self):
        self.closed = False

    def close(self):
        assert not self.closed
        self.closed = True


def test_lifespan_closes_only_its_database_pool(monkeypatch):
    from services.knowledge_library.http import lifespan

    library, courses = Pool(), Pool()
    monkeypatch.setattr(pilot_pool, "_pools", {"library": library, "courses": courses})
    monkeypatch.setenv("LEARNING_LAB_POOL", "1")
    monkeypatch.setenv("KNOWLEDGE_LIBRARY_DSN", "library")

    async def run():
        async with lifespan(None):
            assert not library.closed

    asyncio.run(run())
    assert library.closed and not courses.closed
    pilot_pool.close_pools()
    assert courses.closed
    pilot_pool.close_pools()
