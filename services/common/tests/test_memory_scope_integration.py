from dataclasses import replace
import hashlib
import os
import unittest

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import migrate
from services.common.register import register
from services.memory.scope import ContactNotAuthorized, resolve_contact
from services.memory.register_contact import register_contact

PORT = os.environ.get("TEST_PG_PORT")


@unittest.skipUnless(PORT, "requires disposable PostgreSQL")
class MemoryScopeTest(unittest.TestCase):
    def test_equal_local_ids_are_isolated_and_ambiguous_tenant_fails_closed(self):
        import psycopg
        def connect():
            return psycopg.connect(host="127.0.0.1", port=PORT, user="companion_memory",
                                   password="test-memory", dbname="companion_memory")
        with connect() as db:
            migrate(db, "memory")
            for app, key in [("a", "first"), ("b", "second")]:
                register(db, {"app_id": app, "config_revision": 1, "config": {}, "tenants": ["studio"],
                              "credential": {"sha256": hashlib.sha256(key.encode()).hexdigest(),
                                             "principal": "backend", "permissions": ["session.open"],
                                             "tenants": ["studio"]}})
                binding = {"app_id": app, "tenant": "studio", "principal": "backend", "user": "u7",
                           "persona": "mira", "relation": "relation-" + app, "channel": "web", "audience": "private"}
                register_contact(db, binding)
                register_contact(db, binding)
                with self.assertRaises(ValueError):
                    register_contact(db, binding | {"relation": "changed"})
                with self.assertRaises(ValueError):
                    register_contact(db, binding | {"principal": "unknown"})
        registry = PostgresCredentialRegistry(connect)
        a = registry.authenticate("Bearer first")
        b = registry.authenticate("Bearer second")
        query = dict(user="u7", persona="mira", channel="web", audience="private")
        with connect() as db:
            self.assertEqual(resolve_contact(db, a, **query).relation_id, "relation-a")
            self.assertEqual(resolve_contact(db, b, **query).relation_id, "relation-b")
            with self.assertRaises(ContactNotAuthorized):
                resolve_contact(db, replace(a, principal="unknown"), **query)
            with self.assertRaises(ContactNotAuthorized):
                resolve_contact(db, replace(a, permissions=frozenset()), **query)
            for overrides in [{"user": "other"}, {"persona": "other"}, {"channel": "telegram"}, {"audience": "group"}]:
                with self.assertRaises(ContactNotAuthorized):
                    resolve_contact(db, a, **(query | overrides))
            db.execute("INSERT INTO application_tenants VALUES ('a','other')")
            db.execute("INSERT INTO credential_tenants VALUES (%s,'a','other')", (hashlib.sha256(b"first").digest(),))
            db.execute("INSERT INTO memory_relationships VALUES ('a','other','u7','mira','relation-other')")
            db.execute("INSERT INTO memory_contact_grants VALUES ('a','other','backend','u7','mira','web','private')")
        a = registry.authenticate("Bearer first")
        with connect() as db, self.assertRaises(ContactNotAuthorized):
            resolve_contact(db, a, **query)
