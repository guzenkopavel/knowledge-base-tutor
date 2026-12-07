from datetime import datetime, timezone
import unittest

from services.memory.temporal import temporal_match, time_reading


def instant(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


class TemporalTest(unittest.TestCase):
    def test_weekly_range_ignores_skipped_local_date(self):
        weekly = {'kind': 'stated_preference', 'when': {'precision': 'weekly',
                  'weekday': 'FR', 'zone': 'Pacific/Apia'}}
        def between(start, end):
            return temporal_match(weekly, {'mode': 'between', 'from': instant(start), 'before': instant(end)})
        # The calendar jumped from Thursday December 29 to Saturday December 31.
        self.assertFalse(between('2011-12-29T10:00:00Z', '2011-12-31T10:00:00Z'))
        self.assertTrue(between('2011-12-29T10:00:00Z', '2012-01-06T10:00:00Z'))
        self.assertFalse(between('2012-01-05T09:59:59Z', '2012-01-05T10:00:00Z'))
        self.assertTrue(between('2012-01-05T10:00:00Z', '2012-01-05T10:00:01Z'))

    def test_skipped_specific_day_is_unresolved_and_never_matches(self):
        fact = {'kind': 'reported_event', 'outcome': 'occurred',
                'when': {'precision': 'day', 'date': '2011-12-30', 'zone': 'Pacific/Apia'}}
        view = {'mode': 'between', 'from': instant('2011-12-29T10:00:00Z'),
                'before': instant('2011-12-31T10:00:00Z')}
        self.assertFalse(temporal_match(fact, view))
        self.assertFalse(temporal_match(fact, {'mode': 'at', 'valid_at': instant('2011-12-30T10:00:00Z')}))
        self.assertEqual(time_reading(fact, instant('2012-01-01T00:00:00Z'))['status'], 'unresolved')
        fact['when']['date'] = '9999-12-31'
        self.assertEqual(time_reading(fact, instant('2012-01-01T00:00:00Z'))['status'], 'unresolved')

    def test_day_dst_half_open_and_unresolved_zone(self):
        fact = {'kind':'reported_plan','when':{'precision':'day','date':'2026-03-08','zone':'America/New_York'}}
        def at(s): return temporal_match(fact, {'mode':'at','valid_at':instant(s)})
        self.assertFalse(at('2026-03-08T04:59:59Z'))
        self.assertTrue(at('2026-03-08T05:00:00Z'))
        self.assertTrue(at('2026-03-09T03:59:59Z'))
        self.assertFalse(at('2026-03-09T04:00:00Z'))
        self.assertFalse(temporal_match(fact, {'mode':'between','from':instant('2026-03-09T04:00:00Z'),
                                               'before':instant('2026-03-10T04:00:00Z')}))
        fact['when']['zone'] = None
        self.assertFalse(at('2026-03-08T12:00:00Z'))
        self.assertEqual(time_reading(fact, datetime.now(timezone.utc))['status'],'unresolved')

    def test_plan_cancel_and_rule_end_are_not_confused(self):
        at = instant('2026-12-05T10:00:00Z')
        fact = {'kind':'reported_plan','when':{'precision':'instant','at':'2026-12-05T10:00:00Z'}}
        self.assertTrue(temporal_match(fact,{'mode':'at','valid_at':at}))
        self.assertEqual(time_reading(fact,at)['status'],'planned')
        self.assertEqual(time_reading(fact,at.replace(hour=11))['status'],'outcome_unknown')
        fact['outcome'] = 'cancelled'
        self.assertEqual(time_reading(fact,at)['status'],'cancelled')
        fact['review_after'] = '2026-12-05T09:00:00Z'
        for outcome, status in [('cancelled','cancelled'), ('moved','moved'),
                                ('occurred','occurred'), ('unknown','outcome_unknown')]:
            fact['outcome'] = outcome
            self.assertEqual(time_reading(fact,at)['status'],status)
        rule = {'kind':'stated_preference','effective_until':'2026-12-05T10:00:00Z'}
        self.assertFalse(temporal_match(rule,{'mode':'at','valid_at':at}))
        self.assertEqual(time_reading(rule,at)['status'],'expired')
        upcoming = {'kind':'stated_preference', 'effective_at':'2026-12-06T00:00:00Z',
                    'effective_until':'2026-12-07T00:00:00Z'}
        self.assertEqual(time_reading(upcoming, at)['status'],'planned')
        self.assertEqual(time_reading(upcoming, instant('2026-12-06T00:00:00Z'))['status'],'active')
        self.assertEqual(time_reading(upcoming, instant('2026-12-07T00:00:00Z'))['status'],'expired')
        upcoming['review_after'] = '2026-12-06T12:00:00Z'
        self.assertEqual(time_reading(upcoming, instant('2026-12-06T12:00:00Z'))['status'],'needs_check')
        self.assertEqual(time_reading(upcoming, instant('2026-12-07T00:00:00Z'))['status'],'expired')
        self.assertFalse(temporal_match({'kind':'reported_plan','when':{'precision':'after_event'}},
                                        {'mode':'at','valid_at':at}))
        fact['effective_at']='2026-12-06T00:00:00Z'
        self.assertFalse(temporal_match(fact,{'mode':'between','from':instant('2026-12-05T00:00:00Z'),
                                              'before':instant('2026-12-07T00:00:00Z')}))
