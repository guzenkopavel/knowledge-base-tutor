import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.user_profile.storage_routes import InvalidStorageRoutes, load_storage_routes


class ProfileStorageRoutesTest(unittest.TestCase):
    def test_snapshot_grouping_and_atomic_file_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            path.write_text('{"a":"host=target dbname=profile"}')
            first = load_storage_routes('host=source dbname=profile', path)
            replacement = path.with_suffix('.new')
            replacement.write_text('{"b":"host=target dbname=profile"}')
            replacement.replace(path)
            second = load_storage_routes('host=source dbname=profile', path)
            self.assertEqual(first.for_app('a'), 'host=target dbname=profile')
            self.assertEqual(second.for_app('a'), 'host=source dbname=profile')
            groups = first.group({('a', 'same'): 'a-token', ('b', 'same'): 'b-token'})
            self.assertEqual(groups['host=target dbname=profile'], {('a', 'same'): 'a-token'})
            self.assertEqual(groups['host=source dbname=profile'], {('b', 'same'): 'b-token'})
            self.assertEqual(len(first.databases()), 2)

    def test_invalid_or_missing_file_fails_closed_without_leaking_dsn(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            for value in ('{"a":"host=SECRET","a":"host=other"}',
                          '{"a":"host=SECRET invalid"}', '[1]', '{"a":null}', '{'):
                path.write_text(value)
                with self.assertRaises(InvalidStorageRoutes) as error:
                    load_storage_routes('host=source', path)
                self.assertNotIn('SECRET', str(error.exception))
            path.unlink()
            with self.assertRaises(InvalidStorageRoutes):
                load_storage_routes('host=source', path)

    def test_optional_file_uses_default(self):
        snapshot = load_storage_routes('host=source')
        self.assertEqual(snapshot.for_app('a'), 'host=source')
        self.assertEqual(snapshot.databases(), frozenset({'host=source'}))

    def test_owner_identifier_is_bound_to_route_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            path.write_text('{"a":{"owner_id":"node-a","dsn":"host=target"},"b":"host=old"}')
            snapshot = load_storage_routes('host=source', path)
            self.assertEqual((snapshot.for_app('a'), snapshot.owner_for_app('a','default')),
                             ('host=target','node-a'))
            self.assertEqual(snapshot.owner_for_app('other','default'),'default')
            with self.assertRaises(InvalidStorageRoutes):
                snapshot.owner_for_app('b','default')

    def test_authority_routes_require_enforcement_and_fail_per_unknown_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            path.write_text('{"$owners":{"default":"host=source","other":"host=target"}}')
            with patch.dict('os.environ', {'PROFILE_AUTHORITY_ENFORCED':'0','PROFILE_DEFAULT_OWNER_ID':'default'}):
                with self.assertRaises(InvalidStorageRoutes):
                    load_storage_routes('host=authority', path)
            with patch.dict('os.environ', {'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'default'}), \
                 patch('psycopg.connect') as connect:
                db=connect.return_value.__enter__.return_value
                db.execute.return_value.fetchall.return_value=[('a','other'),('b','missing')]
                snapshot=load_storage_routes('host=authority', path)
                self.assertEqual(snapshot.for_app('a'),'host=target')
                self.assertEqual(snapshot.for_app('new'),'host=source')
                with self.assertRaises(InvalidStorageRoutes):
                    snapshot.for_app('b')
                from services.user_profile.worker_authority import groups
                with self.assertLogs(level='ERROR'):
                    resolved=groups(snapshot,{('a','studio'):'a-token',('b','studio'):'b-token'},True,'default')
                self.assertEqual(resolved,[('host=target',{('a','studio'):'a-token'},'a','other')])
                db.execute.return_value.fetchall.return_value=[('a','default')]
                self.assertEqual(snapshot.for_app('a'),'host=target')


if __name__ == '__main__':
    unittest.main()
