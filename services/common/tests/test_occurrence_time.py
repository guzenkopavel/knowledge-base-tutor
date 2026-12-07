from datetime import datetime, time, timedelta, timezone
import unittest

from services.memory.occurrence_time import AmbiguousReminderTime, in_quiet_hours, is_due, reminder_time, send_deadline


def fact(at, zone, before):
    return {'kind':'reminder_request','when':{'precision':'instant','at':at,'zone':zone},
            'deliver_before':before}


class OccurrenceTimeTest(unittest.TestCase):
    def test_handoff_deadline_never_crosses_quiet_or_dst_boundary(self):
        window=reminder_time(fact('2026-12-05T14:00:00Z','Asia/Novosibirsk','2026-12-05T16:00:00Z'))
        deadline=send_deadline(window,'2026-12-05T14:59:30Z','2026-12-05T15:05:00Z',
                               'Asia/Novosibirsk',time(22),time(8))
        self.assertEqual(deadline,datetime(2026,12,5,15,tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            send_deadline(window,'2026-12-05T15:00:00Z','2026-12-05T15:05:00Z',
                          'Asia/Novosibirsk',time(22),time(8))
        for now,boundary in (('2026-03-08T06:59:30Z','2026-03-08T07:00:00+00:00'),
                             ('2026-11-01T05:59:30Z','2026-11-01T06:00:00+00:00')):
            end=datetime.fromisoformat(now.replace('Z','+00:00'))+timedelta(minutes=10)
            w=reminder_time(fact(now,'America/New_York',end.isoformat()))
            result=send_deadline(w,now,end,'America/New_York',time(1,15),time(1,45))
            self.assertEqual(result,datetime.fromisoformat(boundary))
    def test_exact_window_and_half_open_boundaries(self):
        window=reminder_time(fact('2026-12-05T09:00:00+07:00','Asia/Novosibirsk','2026-12-05T09:10:00+07:00'))
        self.assertFalse(is_due(window,'2026-12-05T01:59:59Z'))
        self.assertTrue(is_due(window,'2026-12-05T02:00:00Z'))
        self.assertTrue(is_due(window,'2026-12-05T02:09:59Z'))
        self.assertFalse(is_due(window,'2026-12-05T02:10:00Z'))
        for value in (fact('2026-12-05T09:00:00+07:00',None,'2026-12-05T09:10:00+07:00'),
                      fact('2026-12-05T09:00:00+03:00','no/such-zone','2026-12-05T09:10:00+03:00'),
                      fact('2026-12-05T09:00:00+07:00','Asia/Novosibirsk','2026-12-05T09:00:00+07:00'),
                      fact('2026-12-05T09:00:00','Asia/Novosibirsk','2026-12-05T09:10:00+07:00')):
            with self.subTest(value=value), self.assertRaises(AmbiguousReminderTime):
                reminder_time(value)

    def test_dst_gap_and_explicit_repeated_local_time(self):
        # UTC is a valid representation even when a separate local zone is
        # supplied. An unoffset local gap is not a valid instant.
        utc=reminder_time(fact('2026-03-08T07:30:00Z','America/New_York','2026-03-08T08:00:00Z'))
        self.assertEqual(utc.due_at.hour,7)
        with self.assertRaises(AmbiguousReminderTime):
            reminder_time(fact('2026-03-08T02:30:00','America/New_York','2026-03-08T08:00:00Z'))
        first=reminder_time(fact('2026-11-01T01:30:00-04:00','America/New_York','2026-11-01T02:30:00-05:00'))
        second=reminder_time(fact('2026-11-01T01:30:00-05:00','America/New_York','2026-11-01T02:30:00-05:00'))
        self.assertEqual((second.due_at-first.due_at).total_seconds(),3600)

    def test_quiet_hours_cross_midnight_and_cover_both_folds(self):
        quiet=lambda at: in_quiet_hours(at,'Asia/Novosibirsk',time(22),time(8))
        self.assertFalse(quiet('2026-12-05T14:59:59Z'))
        self.assertTrue(quiet('2026-12-05T15:00:00Z'))
        self.assertTrue(quiet('2026-12-06T00:59:59Z'))
        self.assertFalse(quiet('2026-12-06T01:00:00Z'))
        for at in ('2026-11-01T05:30:00Z','2026-11-01T06:30:00Z'):
            self.assertTrue(in_quiet_hours(at,'America/New_York',time(1),time(2)))
        self.assertFalse(in_quiet_hours(datetime(2026,12,5,12,tzinfo=timezone.utc),'UTC',time(13),time(14)))
        with self.assertRaises(ValueError):
            in_quiet_hours('2026-12-05T12:00:00Z','UTC',time(1),time(1))


if __name__=='__main__':
    unittest.main()
