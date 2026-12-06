import os
from pathlib import Path
import shutil
import tempfile
import unittest

from services.common.migrate import ROOT, migrate


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class TransferGateUpgradeTest(unittest.TestCase):
    def test_upgrade_backfills_existing_apps_and_initializes_new_apps(self):
        import psycopg
        dsn = (f"postgresql://companion_user_profile:test-user@127.0.0.1:"
               f"{os.environ['TEST_PG_PORT']}/companion_user_profile")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / 'services/common', root / 'services/common')
            shutil.copytree(ROOT / 'services/user-profile/migrations', root / 'services/user-profile/migrations')
            (root / 'services/user-profile/migrations/0022_transfer_gate.sql').unlink()
            (root / 'services/user-profile/migrations/0023_app_legacy_boundary.sql').unlink()
            (root / 'services/user-profile/migrations/0024_ownership_authority.sql').unlink()
            (root / 'services/user-profile/migrations/0025_ownership_decisions.sql').unlink()
            (root / 'services/user-profile/migrations/0026_decision_gate_epoch.sql').unlink()
            (root / 'services/user-profile/migrations/0027_storage_identity.sql').unlink()
            (root / 'services/user-profile/migrations/0028_owner_storage_bindings.sql').unlink()
            (root / 'services/user-profile/migrations/0029_transfer_abort.sql').unlink()
            (root / 'services/user-profile/migrations/0030_remote_bootstrap.sql').unlink()
            (root / 'services/user-profile/migrations/0031_transfer_requires_authority.sql').unlink()
            with psycopg.connect(dsn) as db:
                migrate(db, 'user-profile', root)
                db.execute("INSERT INTO applications VALUES ('before-upgrade',1,'{}'::jsonb)")
            # Upgrade through the prior release and leave an actual reserved
            # closure in place before applying the new authority marker.
            prior = root / 'prior'
            shutil.copytree(ROOT / 'services/common', prior / 'services/common')
            shutil.copytree(ROOT / 'services/user-profile/migrations', prior / 'services/user-profile/migrations')
            (prior / 'services/user-profile/migrations/0031_transfer_requires_authority.sql').unlink()
            with psycopg.connect(dsn) as db:
                migrate(db, 'user-profile', prior)
                db.execute("""UPDATE user_profile_transfer_gates SET closed=true,epoch=1,
                    closure_transition='b9f8e55c-820d-40e8-85e3-6f59d784a98a' WHERE app_id='before-upgrade'""")
            with psycopg.connect(dsn) as db:
                migrate(db, 'user-profile')
                db.execute("INSERT INTO applications VALUES ('after-upgrade',1,'{}'::jsonb)")
                self.assertEqual(db.execute('''SELECT app_id,closed,epoch FROM user_profile_transfer_gates
                    WHERE app_id IN ('before-upgrade','after-upgrade') ORDER BY app_id''').fetchall(),
                    [('after-upgrade',False,0),('before-upgrade',True,1)])
                self.assertEqual(db.execute('''SELECT app_id,requires_authority FROM user_profile_transfer_gates
                    WHERE app_id IN ('before-upgrade','after-upgrade') ORDER BY app_id''').fetchall(),
                    [('after-upgrade',False),('before-upgrade',True)])
                boundary=db.execute('SELECT migrated_at FROM user_profile_commit_boundary').fetchone()[0]
                self.assertEqual(db.execute('''SELECT app_id,legacy_boundary FROM user_profile_transfer_gates
                    WHERE app_id IN ('before-upgrade','after-upgrade') ORDER BY app_id''').fetchall(),
                    [('after-upgrade',boundary),('before-upgrade',boundary)])
                identity=db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
                self.assertEqual(db.execute('''SELECT count(*) FROM user_profile_transfer_gates
                    WHERE closure_transition IS NOT NULL''').fetchone()[0],1)
                self.assertEqual(db.execute('SELECT count(*) FROM user_profile_ownership_aborts').fetchone()[0],0)
            with psycopg.connect(dsn) as db:
                migrate(db,'user-profile')
                self.assertEqual(db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0],identity)
