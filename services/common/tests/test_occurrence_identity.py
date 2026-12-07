from datetime import datetime, timedelta, timezone
import unittest

from services.memory.occurrence_identity import occurrence_id


class OccurrenceIdentityTest(unittest.TestCase):
    def test_scoped_stable_identifier_and_reschedule(self):
        scope=('app','tenant','user','persona')
        now=datetime(2026,12,5,12,tzinfo=timezone.utc)
        expected=occurrence_id(scope,'record-1',now)
        self.assertEqual(expected,occurrence_id(list(scope),'record-1',now.astimezone(timezone(timedelta(hours=7)))))
        self.assertNotEqual(expected,occurrence_id(scope,'record-1',now+timedelta(microseconds=1)))
        self.assertNotEqual(expected,occurrence_id(scope,'record-2',now))
        for index in range(4):
            changed=list(scope)
            changed[index]+='-other'
            self.assertNotEqual(expected,occurrence_id(changed,'record-1',now))
        with self.assertRaises(ValueError):
            occurrence_id(scope,'record-1',now.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            occurrence_id(('app','tenant','user',''), 'record-1',now)


if __name__=='__main__':
    unittest.main()
