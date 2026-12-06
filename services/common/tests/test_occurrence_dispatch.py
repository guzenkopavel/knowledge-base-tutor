from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from services.memory.events import StaleContext
from services.memory.occurrence_dispatch import poll
from services.memory.occurrence_candidates import _condition_allows
from services.memory.event_conditions import UnresolvedCondition
from services.memory.profile_projection_client import ProfileUnavailable
from services.memory.scope import ContactNotAuthorized


class OccurrenceDispatchTest(unittest.TestCase):
    def test_reminder_end_condition_requires_definite_current_authority(self):
        now=datetime(2026,12,5,9,tzinfo=timezone.utc)
        fact={'until_event':{'id':'source','rev':1}}
        args=(object(),object(),'session',object(),'record',1,fact,now)
        with patch('services.memory.event_conditions.condition_bounds',return_value=(None,None,False,[])) as bounds:
            self.assertTrue(_condition_allows(*args))
            self.assertEqual(bounds.call_args.args[-1],'initiative')
        with patch('services.memory.event_conditions.condition_bounds',return_value=(None,now,False,[])):
            self.assertFalse(_condition_allows(*args))
        with patch('services.memory.event_conditions.condition_bounds',return_value=(None,None,False,[(now,now+timedelta(seconds=1))])):
            self.assertFalse(_condition_allows(*args))
        with patch('services.memory.event_conditions.condition_bounds',side_effect=UnresolvedCondition):
            self.assertFalse(_condition_allows(*args))

    def test_poll_rechecks_owner_snapshot_and_local_barrier(self):
        now=datetime(2026,12,5,9,tzinfo=timezone.utc)
        identity=SimpleNamespace(permissions={'product.dispatch'})
        scope=('app','tenant','user','persona')
        stamp=(4,2,1)
        locked=(None,scope,stamp,now,b'grant')
        item={'occurrence_id':'o','record_id':'m','record_rev':1,'due_at':now,
              'deliver_before':now+timedelta(minutes=5),'content':'secret','policy_epoch':2}
        profile=SimpleNamespace(scope=scope,stamp=stamp,expires=now+timedelta(minutes=1),request={},snapshot='s',
                                version=3,dictionary=1,value_hash=b'hash')
        db=SimpleNamespace(transaction=lambda:nullcontext())
        with patch('services.memory.occurrence_dispatch.capture',return_value=profile), \
             patch('services.memory.occurrence_dispatch.fetch',return_value=profile), \
             patch('services.memory.occurrence_dispatch._locked',return_value=locked), \
             patch('services.memory.occurrence_dispatch.due_candidates',return_value=[item]):
            result=poll(db,identity,'session')
            self.assertEqual(result['state'],'polled')
            self.assertNotIn('secret',str(result))
            self.assertEqual(result['items'][0]['occurrence_id'],'o')
        changed=SimpleNamespace(version=4,dictionary=1,value_hash=b'hash',expires=profile.expires)
        with patch('services.memory.occurrence_dispatch.capture',return_value=profile), \
             patch('services.memory.occurrence_dispatch.fetch',return_value=changed), \
             patch('services.memory.occurrence_dispatch._locked',return_value=locked), \
             patch('services.memory.occurrence_dispatch.due_candidates',return_value=[item]):
            with self.assertRaises(StaleContext):
                poll(db,identity,'session')
        with patch('services.memory.occurrence_dispatch.capture',side_effect=ProfileUnavailable):
            with self.assertRaises(ProfileUnavailable):
                poll(db,identity,'session')
        with self.assertRaises(ContactNotAuthorized):
            poll(db,SimpleNamespace(permissions=set()),'session')


if __name__=='__main__':
    unittest.main()
