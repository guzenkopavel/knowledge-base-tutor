"""Migration integration: execute only against disposable PostgreSQL databases."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from services.common.migrate import migrate, OWNERS, ROOT

PORT = os.environ.get("TEST_PG_PORT")
PASSWORDS = {"memory": "test-memory", "user-profile": "test-user", "agent-profile": "test-agent"}


@unittest.skipUnless(PORT, "requires disposable PostgreSQL")
class MigrationsTest(unittest.TestCase):
    def connect(self, service):
        import psycopg
        return psycopg.connect(host="127.0.0.1", port=PORT, user=OWNERS[service],
                               password=PASSWORDS[service], dbname=OWNERS[service])

    def test_owner_checks_repeat_immutability_and_atomicity(self):
        import psycopg
        for service in PASSWORDS:
            with self.subTest(service=service):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    common = root / "services/common"
                    local = root / "services" / service / "migrations"
                    common.mkdir(parents=True)
                    local.mkdir(parents=True)
                    shutil.copy(ROOT / "services/common/registry.sql", common / "registry.sql")
                    # Never claim a pre-existing untracked schema as our baseline.
                    with self.connect(service) as db:
                        db.execute("CREATE TABLE applications (unexpected int)")
                    with self.assertRaises(ValueError), self.connect(service) as db:
                        migrate(db, service, root)
                    with self.connect(service) as db:
                        db.execute("DROP TABLE applications")
                    def apply():
                        with self.connect(service) as db:
                            migrate(db, service, root)
                    # Simultaneous startup serializes the initial migration.
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        list(pool.map(lambda _: apply(), range(2)))
                    apply()
                    # Changes to an already applied file block later work, which must roll back.
                    (common / "registry.sql").write_text("SELECT 1;\n")
                    (local / "0002_next.sql").write_text("CREATE TABLE must_not_exist (id int);\n")
                    with self.assertRaises(ValueError), self.connect(service) as db:
                        migrate(db, service, root)
                    with self.connect(service) as db:
                        self.assertIsNone(db.execute("SELECT to_regclass('public.must_not_exist')").fetchone()[0])
                    shutil.copy(ROOT / "services/common/registry.sql", common / "registry.sql")
                    with self.connect(service) as db:
                        migrate(db, service, root)
                    # A missing previously applied migration rejects downgrade.
                    (local / "0002_next.sql").unlink()
                    with self.assertRaises(ValueError), self.connect(service) as db:
                        migrate(db, service, root)
                    # A newly inserted lower migration cannot run out of order.
                    (local / "0002_next.sql").write_text("CREATE TABLE must_not_exist (id int);\n")
                    (local / "0001_old.sql").write_text("SELECT 1;\n")
                    with self.assertRaises(ValueError), self.connect(service) as db:
                        migrate(db, service, root)
            with psycopg.connect(host="127.0.0.1", port=PORT, user="postgres", password="test-admin", dbname=OWNERS[service]) as db:
                with self.assertRaises(ValueError):
                    migrate(db, service)
