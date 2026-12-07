import json
from pathlib import Path
import tempfile
import unittest

from services.common.release_image_lock import compare


class ReleaseImageLockTest(unittest.TestCase):
    def test_subset_must_match_each_release_service(self):
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / 'release.json'
            candidate = Path(directory) / 'candidate.json'
            image = lambda value: {'image': 'sha256:' + value * 64}
            release.write_text(json.dumps({'services': {'memory': image('a'), 'postgres': image('b')}}))
            def write(services):
                candidate.write_text(json.dumps({'services': services}))
            write({'memory': image('a')})
            self.assertEqual(compare(release, candidate), 1)
            write({'memory': image('a'), 'unused': image('b')})
            self.assertEqual(compare(release, candidate, ['memory']), 1)
            with self.assertRaises(ValueError):
                compare(release, candidate, ['memory', 'unused'])
            with self.assertRaises(ValueError):
                compare(release, candidate, ['postgres'])
            for services in ({}, {'memory': image('b')}, {'worker': image('a')},
                             {'memory': {'image': 'latest'}}, {'memory': image('a') | {'extra': 1}}):
                with self.subTest(services=services), self.assertRaises(ValueError):
                    write(services)
                    compare(release, candidate)


if __name__ == '__main__':
    unittest.main()
