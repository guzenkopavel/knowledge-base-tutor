"""Concurrent PostgreSQL evidence for the private occurrence ledger."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import os
import unittest

from services.common.migrate import migrate
from services.common.register import register
from services.memory.occurrence_attempts import AttemptConflict, acknowledge, claim
from services.memory.occurrence_identity import occurrence_id
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class OccurrenceAttemptsTest(unittest.TestCase):
    def test_concurrent_claims_uncertain_outcome_and_app_isolation(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('occurrence-ledger-a','occurrence-ledger-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'r','channel':'web','audience':'private','speakers':[]})
                db.execute('''INSERT INTO memory_records(record_id,app_id,tenant_id,user_id,persona_id,
                  scene_key,branch,area,current_rev) VALUES (%s,%s,'studio','u','p','','main','relation',1)''',
                  ('record-'+app,app))
        now=datetime(2026,12,5,2,tzinfo=timezone.utc)
        def take(app, attempt, *, clock=now):
            with psycopg.connect(dsn) as db, db.transaction():
                return claim(db,(app,'studio','u','p'),'same-occurrence','record-'+app,now,
                    attempt,'backend','session','telegram',1,1,clock,now+timedelta(seconds=30),
                    now+timedelta(minutes=10))
        def concurrent(attempt):
            try:
                take(apps[0],attempt)
                return attempt
            except AttemptConflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners=list(pool.map(concurrent,('first','second')))
        winner=next(x for x in winners if x is not None)
        self.assertEqual(sum(x is not None for x in winners),1)
        # Repeating the winning claim cannot extend its original send deadline.
        self.assertEqual(take(apps[0],winner),now+timedelta(seconds=30))
        with psycopg.connect(dsn) as db, db.transaction():
            with self.assertRaises(AttemptConflict):
                claim(db,(apps[0],'studio','u','p'),'same-occurrence','record-'+apps[0],now,winner,
                      'backend','session','telegram',1,1,now,now+timedelta(seconds=10),now+timedelta(minutes=10))
        with self.assertRaises(AttemptConflict):
            take(apps[0],winner,clock=now+timedelta(seconds=31))
        # A second application may use exactly the same local identifiers.
        self.assertEqual(take(apps[1],winner),now+timedelta(seconds=30))
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(acknowledge(db,apps[0],'studio','same-occurrence',winner,'backend','unknown'),'unknown')
        with self.assertRaises(AttemptConflict):
            take(apps[0],'third')
        with psycopg.connect(dsn) as db, db.transaction():
            with self.assertRaises(AttemptConflict):
                acknowledge(db,apps[0],'studio','same-occurrence',winner,'backend','not_sent')
            self.assertEqual(acknowledge(db,apps[0],'studio','same-occurrence',winner,'backend',
                                         'not_sent','independent-proof'),'not_sent')
            self.assertEqual(acknowledge(db,apps[0],'studio','same-occurrence',winner,'backend',
                                         'not_sent','independent-proof'),'not_sent')
            with self.assertRaises(AttemptConflict):
                acknowledge(db,apps[0],'studio','same-occurrence',winner,'backend','delivered','different')
        self.assertEqual(take(apps[0],'third'),now+timedelta(seconds=30))
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(acknowledge(db,apps[0],'studio','same-occurrence','third','backend',
                                         'delivered','channel-1'),'delivered')
            with self.assertRaises(AttemptConflict):
                acknowledge(db,apps[1],'studio','same-occurrence',winner,'other','delivered','channel-1')
        with self.assertRaises(AttemptConflict):
            take(apps[0],'fourth')
        # Recompute the identifier after reconnecting, including a different
        # textual timezone representation of the same absolute instant.
        moved=now+timedelta(minutes=1)
        scope=(apps[0],'studio','u','p')
        stable=occurrence_id(scope,'record-'+apps[0],moved)
        with psycopg.connect(dsn) as db, db.transaction():
            claim(db,scope,stable,'record-'+apps[0],moved,'moved-attempt','backend','session','telegram',1,1,
                  moved,moved+timedelta(seconds=30),moved+timedelta(minutes=10))
        recomputed=occurrence_id(scope,'record-'+apps[0],moved.astimezone(timezone(timedelta(hours=7))))
        self.assertEqual(stable,recomputed)
        with psycopg.connect(dsn) as db, db.transaction():
            with self.assertRaises(AttemptConflict):
                claim(db,scope,recomputed,'record-'+apps[0],moved,'competing','backend','session','web',1,1,
                      moved,moved+timedelta(seconds=30),moved+timedelta(minutes=10))
        # Revocation prevents a repeat claim even if its send deadline remains
        # open; reconciling an already-issued attempt is a separate operation.
        with psycopg.connect(dsn) as db:
            db.execute('UPDATE memory_records SET revoked_at=clock_timestamp() WHERE record_id=%s',
                       ('record-'+apps[1],))
        with self.assertRaises(AttemptConflict):
            take(apps[1],winner)
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(acknowledge(db,apps[1],'studio','same-occurrence',winner,'backend',
                                         'delivered','other-channel-receipt'),'delivered')


if __name__ == '__main__':
    unittest.main()
