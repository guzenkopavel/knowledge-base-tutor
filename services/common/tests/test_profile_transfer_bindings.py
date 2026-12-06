import json
from pathlib import Path
import tempfile
import unittest

from services.user_profile.transfer_bindings import load_bindings


class ProfileTransferBindingsTest(unittest.TestCase):
    def test_invalid_files_fail_closed_without_exposing_credentials(self):
        secret = 'secret-should-not-be-logged'
        authority=f'host=authority port=5432 dbname=profile user=operator password={secret}'
        first='host=first port=5432 dbname=profile user=operator'
        second='host=second port=5432 dbname=profile user=operator'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bindings.json'
            invalid = [
                '{"authority_dsn":"bad", "owners":{"a":"x", "a":"y"}}',
                json.dumps({'authority_dsn': authority, 'owners': {'a':first,'b':first+' password=other'}}),
                json.dumps({'authority_dsn': authority, 'owners': {'a':first,'bad owner':second}}),
                json.dumps({'authority_dsn': authority, 'owners': {}}),
                json.dumps({'authority_dsn': authority, 'owners': {'a':first,'b':'host=second'}}),
                json.dumps({'authority_dsn': authority, 'owners': {'a':first,'b':second+' service=hidden'}}),
            ]
            for content in invalid:
                with self.subTest(content_length=len(content)):
                    path.write_text(content)
                    with self.assertRaises(ValueError) as caught:
                        load_bindings(path)
                    self.assertNotIn(secret, str(caught.exception))

    def test_snapshot_does_not_change_with_file_and_rejects_unknown_owners(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bindings.json'
            first='host=first port=5432 dbname=profile user=operator'
            second='host=second port=5432 dbname=profile user=operator'
            path.write_text(json.dumps({'authority_dsn':'host=authority port=5432 dbname=profile user=operator',
                                        'owners':{'a':first,'b':second}}))
            snapshot = load_bindings(path)
            path.write_text('{}')
            self.assertEqual(snapshot._pair('a','b'),(first,second))
            for pair in (('a','a'),('a','missing')):
                with self.assertRaises(ValueError):
                    snapshot._pair(*pair)
            with self.assertRaises(ValueError):
                load_bindings(path)

    def test_single_owner_is_valid_for_bootstrap_but_not_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bindings.json'
            dsn='host=first port=5432 dbname=profile user=operator'
            path.write_text(json.dumps({'authority_dsn':dsn,'owners':{'source':dsn}}))
            snapshot=load_bindings(path)
            with self.assertRaises(ValueError):
                snapshot._pair('source','other')
