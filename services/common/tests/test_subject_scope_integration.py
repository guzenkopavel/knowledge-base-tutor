from dataclasses import replace
import hashlib
import os
import unittest

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import migrate, OWNERS
from services.common.register import register
from services.common.register_subject import register_subject
from services.common.subject_scope import SubjectNotAuthorized, resolve_subject

PORT = os.environ.get("TEST_PG_PORT")


@unittest.skipUnless(PORT, "requires disposable PostgreSQL")
class SubjectScopeTest(unittest.TestCase):
    def test_subjects_are_isolated_and_ambiguous_tenants_are_closed(self):
        import psycopg
        for service, password in (("user-profile", "test-user"), ("agent-profile", "test-agent")):
            def connect():
                return psycopg.connect(host="127.0.0.1", port=PORT, user=OWNERS[service],
                                       password=password, dbname=OWNERS[service])
            with self.subTest(service=service):
                with connect() as db:
                    migrate(db, service)
                    for app, token in (("a", "first"), ("b", "second")):
                        register(db, {"app_id": app, "config_revision": 1, "config": {}, "tenants": ["studio"],
                            "credential": {"sha256": hashlib.sha256(token.encode()).hexdigest(),
                                           "principal": "backend", "permissions": ["profile.manage"], "tenants": ["studio"]}})
                        grant = {"app_id": app, "tenant": "studio", "principal": "backend", "user": "u7"}
                        register_subject(db, grant)
                        register_subject(db, grant)
                        with self.assertRaises(ValueError):
                            register_subject(db, grant | {"principal": "unknown"})
                registry = PostgresCredentialRegistry(connect)
                a, b = registry.authenticate("Bearer first"), registry.authenticate("Bearer second")
                with connect() as db:
                    self.assertEqual(resolve_subject(db, a, "u7", "profile.manage"), "studio")
                    self.assertEqual(resolve_subject(db, b, "u7", "profile.manage"), "studio")
                    for identity, user, permission in ((a, "other", "profile.manage"), (a, "u7", "profile.read"),
                                                        (replace(a, principal="unknown"), "u7", "profile.manage")):
                        with self.assertRaises(SubjectNotAuthorized):
                            resolve_subject(db, identity, user, permission)
                    db.execute("INSERT INTO application_tenants VALUES ('a','other')")
                    db.execute("INSERT INTO credential_tenants VALUES (%s,'a','other')", (hashlib.sha256(b'first').digest(),))
                    db.execute("INSERT INTO service_subject_grants VALUES ('a','other','backend','u7')")
                a = registry.authenticate("Bearer first")
                with connect() as db, self.assertRaises(SubjectNotAuthorized):
                    resolve_subject(db, a, "u7", "profile.manage")
