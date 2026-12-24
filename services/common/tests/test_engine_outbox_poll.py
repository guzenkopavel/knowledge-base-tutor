import unittest
from unittest.mock import patch

from services.memory.engine_worker import OutboxPoll


class OutboxTest(unittest.TestCase):
    def test_partial_batch_yields_full_batch_drains_and_restart_polls(self):
        with patch("services.memory.engine_worker.register_outbox", side_effect=[0,100,1,0]) as read:
            poll = OutboxPoll()
            conn = object()
            poll.poll(conn, 0)
            poll.poll(conn, 0.1)
            self.assertEqual(read.call_count, 1)
            poll.poll(conn, 0.2)
            poll.poll(conn, 0.201)
            poll.poll(conn, 0.202)
            self.assertEqual(read.call_count, 3)
            OutboxPoll().poll(conn, 0.203)
            self.assertEqual(read.call_count, 4)
            read.assert_called_with(conn, limit=100)
