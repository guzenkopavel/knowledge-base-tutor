import os
import subprocess
import unittest


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'),'requires disposable PostgreSQL')
class MemobaseProvisionTest(unittest.TestCase):
    def test_control_database_is_idempotent_and_isolated(self):
        import psycopg
        port=os.environ['TEST_PG_PORT']
        command=['docker','exec','-e','MEMOBASE_CONTROL_DB_PASSWORD=test-control',
                 os.environ['TEST_PG_CONTAINER'],'sh','/tmp/provision-memobase-control.sh']
        for _ in range(2):
            result=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
        control=f'postgresql://companion_memobase_control:test-control@127.0.0.1:{port}'
        with psycopg.connect(control+'/companion_memobase_control') as db:
            self.assertEqual(db.execute("SELECT extname FROM pg_extension WHERE extname='vector'").fetchone()[0],'vector')
        for database in ('companion_memory','companion_user_profile','companion_agent_profile','companion_hindsight'):
            with self.subTest(database=database), self.assertRaises(psycopg.OperationalError):
                psycopg.connect(control+'/'+database,connect_timeout=3)
        with self.assertRaises(psycopg.OperationalError):
            psycopg.connect(f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memobase_control',connect_timeout=3)
        admin=f'postgresql://postgres:test-admin@127.0.0.1:{port}/postgres'
        with psycopg.connect(admin,autocommit=True) as db:
            db.execute('ALTER ROLE companion_memobase_control CREATEDB')
            try:
                result=subprocess.run(command,capture_output=True,text=True)
                self.assertNotEqual(result.returncode,0)
            finally:
                db.execute('ALTER ROLE companion_memobase_control NOCREATEDB')


if __name__=='__main__':
    unittest.main()
