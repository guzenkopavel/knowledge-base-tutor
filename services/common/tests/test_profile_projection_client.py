"""Bounded cross-service profile pagination, including malformed owners."""
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from services.memory.profile_projection_client import fetch, _request, ProfileUnavailable


class ProjectionPaginationTest(unittest.TestCase):
    expiry = datetime(2030, 1, 1, tzinfo=timezone.utc)
    scope = ('app', 'tenant', 'user', 'persona')

    def test_missing_or_future_revision_time_is_not_trusted(self):
        body = {'as_of':'2026-12-04T12:00:00Z','known_at':'2026-12-04T12:00:00Z'}
        feature = {'view_id':'one','revision':1,'field':'music.instrument','value':'альт',
                   'qualifier':{},'use':'on_request'}
        response = Mock(status_code=200)
        def reply(item):
            response.json.return_value = {'profile_snapshot':'snapshot','profile_version':1,
                'dictionary_revision':1,'features':[item],'next_cursor':None,
                'expires_at':'2026-12-04T12:01:00Z'}
            return response
        with patch.dict('os.environ', {'MEMORY_PROFILE_ROUTES_FILE':'routes','USER_PROFILE_API_URL':'http://owner'}), \
             patch('services.memory.profile_projection_client.read_routes',return_value={('app','tenant'):'token'}):
            for item in (feature, feature | {'revised_at':'2026-12-04T12:00:01Z'}):
                with self.assertRaises(ProfileUnavailable):
                    _request(self.scope,body,post=lambda *args, **kwargs: reply(item))
            value, _ = _request(self.scope,body,post=lambda *args, **kwargs: reply(
                feature | {'revised_at':'2026-12-04T11:59:59Z'}))
            self.assertEqual(value['features'][0]['revised_at'],'2026-12-04T11:59:59Z')

    def page(self, features, cursor):
        return ({'profile_snapshot':'snapshot', 'profile_version':1, 'dictionary_revision':1,
                 'features':features, 'next_cursor':cursor}, self.expiry)

    def test_change_projection_rejects_revision_at_or_before_baseline(self):
        body = {'as_of':'2026-12-04T12:00:00Z','known_at':'2026-12-04T12:00:00Z',
                'mode':'changes','since_profile_version':1}
        feature = {'view_id':'one','revision':1,'field':'music.instrument','value':'альт',
                   'qualifier':{},'use':'on_request','revised_at':'2026-12-04T11:59:59Z'}
        response = Mock(status_code=200)
        def reply(version):
            response.json.return_value = {'profile_snapshot':'snapshot','profile_version':2,
                'dictionary_revision':1,'features':[feature | {'changed_version':version}],
                'next_cursor':None,'expires_at':'2026-12-04T12:01:00Z'}
            return response
        with patch.dict('os.environ', {'MEMORY_PROFILE_ROUTES_FILE':'routes','USER_PROFILE_API_URL':'http://owner'}), \
             patch('services.memory.profile_projection_client.read_routes',return_value={('app','tenant'):'token'}):
            with self.assertRaises(ProfileUnavailable):
                _request(self.scope,body,post=lambda *args, **kwargs: reply(1))
            value, _ = _request(self.scope,body,post=lambda *args, **kwargs: reply(2))
            self.assertEqual(value['features'][0]['changed_version'],2)

    def test_valid_pages_are_pinned(self):
        first = {'view_id':'one','revision':1}
        second = {'view_id':'two','revision':1}
        with patch('services.memory.profile_projection_client._request',
                   side_effect=[self.page([first],'cursor1'), self.page([second],None)]) as request:
            projection = fetch(self.scope, (1,1,1), {'purpose':'direct_answer'})
        self.assertEqual(projection.features, (first,second))
        self.assertEqual(request.call_args_list[1].args[1]['profile_snapshot'], 'snapshot')

    def test_empty_continuation_after_nonempty_page_fails_closed(self):
        first = {'view_id':'one','revision':1}
        with patch('services.memory.profile_projection_client._request',
                   side_effect=[self.page([first],'cursor1'), self.page([],'cursor2')]) as request:
            with self.assertRaises(ProfileUnavailable):
                fetch(self.scope, (1,1,1), {'purpose':'direct_answer'})
        self.assertEqual(request.call_count,2)

    def test_repeated_cursor_fails_closed(self):
        first = {'view_id':'one','revision':1}
        second = {'view_id':'two','revision':1}
        with patch('services.memory.profile_projection_client._request',
                   side_effect=[self.page([first],'cursor1'), self.page([second],'cursor1')]) as request:
            with self.assertRaises(ProfileUnavailable):
                fetch(self.scope, (1,1,1), {'purpose':'direct_answer'})
        self.assertEqual(request.call_count,2)

    def test_same_assertion_with_different_revisions_fails_closed(self):
        first = {'view_id':'one','revision':1}
        conflicting = {'view_id':'one','revision':2}
        with patch('services.memory.profile_projection_client._request',
                   side_effect=[self.page([first],'cursor1'), self.page([conflicting],None)]):
            with self.assertRaises(ProfileUnavailable):
                fetch(self.scope, (1,1,1), {'purpose':'direct_answer'})


if __name__ == '__main__':
    unittest.main()
