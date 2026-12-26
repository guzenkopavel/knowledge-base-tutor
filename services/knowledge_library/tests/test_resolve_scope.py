"""Request-local reuse is safe only while database locks are held."""

from types import SimpleNamespace

import pytest

from services.knowledge_library import catalog


@pytest.mark.parametrize("autocommit,expected", [(False, 1), (True, 2)])
def test_resolve_scope_does_not_share_mutable_rights_or_cross_requests(monkeypatch, autocommit, expected):
    revision_calls = []

    class Connection:
        def __init__(self):
            self.autocommit = autocommit

        def execute(self, *args):
            revision_calls.append(1)
            return self

        def fetchone(self):
            return {"title": "immutable"}, ["teach", "model"]

    db = Connection()
    actor = SimpleNamespace(app="a", tenant="t", subject="s", principal="p",
                            permissions=frozenset({"knowledge.read"}))
    ref = {"collectionId": "c", "objectId": "o", "revision": 1}
    calls = []

    def access(*args):
        calls.append(1)
        return {"teach", "model"}, 2

    def resolve(*args):
        rights, policy = catalog._access(db, actor, "c", "teach", ref)
        rights.intersection_update({"teach"})
        again, same_policy = catalog._access(db, actor, "c", "teach", ref)
        assert again == {"teach", "model"} and policy == same_policy == 2
        assert catalog._revision(db, "c", "o", 1) == catalog._revision(db, "c", "o", 1)
        return "ok"

    monkeypatch.setattr(catalog, "access", access)
    monkeypatch.setattr(catalog, "_resolve", resolve)
    for _ in range(2):
        before = len(calls)
        revisions_before = len(revision_calls)
        assert catalog.resolve(db, actor, {}) == "ok"
        assert len(calls) - before == expected
        assert len(revision_calls) - revisions_before == expected
    assert catalog._locked_access.get() is None and catalog._locked_revisions.get() is None


def test_resolve_clears_scope_on_failure(monkeypatch):
    def fail(*args):
        raise ValueError("failed")

    monkeypatch.setattr(catalog, "_resolve", fail)
    with pytest.raises(ValueError):
        catalog.resolve(SimpleNamespace(autocommit=False), None, {})
    assert catalog._locked_access.get() is None and catalog._locked_revisions.get() is None
