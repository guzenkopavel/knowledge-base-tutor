import os
from pathlib import Path
import unittest

PORT = os.environ.get('TEST_PG_PORT')
MIGRATION = Path(__file__).resolve().parents[2] / 'agent-profile/migrations/0006_delegated_intentions.sql'


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class DelegationMigrationTest(unittest.TestCase):
    def test_adapter_upgrade_preserves_selection_and_sets_defaults_only_for_new_apps(self):
        import psycopg
        dsn = f'postgresql://companion_agent_profile:test-agent@127.0.0.1:{PORT}/companion_agent_profile'
        migration = MIGRATION.parent / '0007_app_adapter_state.sql'
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute('CREATE SCHEMA adapter_upgrade')
            db.execute('SET search_path TO adapter_upgrade')
            db.execute('''CREATE TABLE applications(app_id text PRIMARY KEY);
              CREATE TABLE agent_profile_adapter_state(singleton boolean PRIMARY KEY,adapter text,generation bigint);
              INSERT INTO agent_profile_adapter_state VALUES (true,'payload',7);
              INSERT INTO applications VALUES ('a'),('b')''')
            with db.transaction():
                db.execute(migration.read_text())
            self.assertEqual(db.execute('SELECT app_id,adapter,generation FROM agent_profile_app_adapters ORDER BY app_id').fetchall(),
                             [('a','payload',7),('b','payload',7)])
            db.execute("UPDATE agent_profile_app_adapters SET adapter='sql',generation=8 WHERE app_id='a'")
            db.execute("UPDATE agent_profile_adapter_state SET adapter='sql' WHERE singleton=true")
            db.execute("INSERT INTO applications VALUES ('c')")
            self.assertEqual(db.execute('SELECT app_id,adapter FROM agent_profile_app_adapters ORDER BY app_id').fetchall(),
                             [('a','sql'),('b','payload'),('c','sql')])

    def test_preserves_known_receipt_and_rejects_ambiguous_owner(self):
        import psycopg
        dsn = f'postgresql://companion_agent_profile:test-agent@127.0.0.1:{PORT}/companion_agent_profile'
        with psycopg.connect(dsn, autocommit=True) as db:
            for schema, ambiguous in [('receipt_valid', False), ('receipt_ambiguous', True)]:
                db.execute(f'CREATE SCHEMA {schema}')
                db.execute(f'SET search_path TO {schema}')
                db.execute('''CREATE TABLE service_subject_grants(app_id text,tenant_id text,principal text,user_id text);
                  CREATE TABLE agent_persona_intentions(app_id text,tenant_id text,principal text,operation text,
                    intention_key text,body_hash bytea,response jsonb,created_at timestamptz DEFAULT now(),
                    PRIMARY KEY(app_id,tenant_id,principal,operation,intention_key));
                  INSERT INTO service_subject_grants VALUES ('a','t','p','u1');
                  INSERT INTO agent_persona_intentions VALUES ('a','t','p','create','key',decode('01','hex'),'{}',now())''')
                if ambiguous:
                    db.execute("INSERT INTO service_subject_grants VALUES ('a','t','p','u2')")
                    with self.assertRaises(psycopg.Error):
                        with db.transaction(): db.execute(MIGRATION.read_text())
                    self.assertIsNone(db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name='agent_persona_intentions' AND column_name='user_id'", (schema,)).fetchone())
                else:
                    with db.transaction(): db.execute(MIGRATION.read_text())
                    self.assertEqual(db.execute('SELECT user_id,intention_key FROM agent_persona_intentions').fetchone(), ('u1','key'))
                    db.execute("INSERT INTO agent_persona_intentions(app_id,tenant_id,principal,user_id,operation,intention_key) VALUES ('a','t','p','u2','create','key')")
                    self.assertEqual(db.execute('SELECT count(*) FROM agent_persona_intentions').fetchone()[0], 2)
