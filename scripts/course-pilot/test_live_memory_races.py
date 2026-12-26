"""AT-03 read races on the disposable Memory PG only. No provider calls."""
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from threading import Event
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg
import pytest

from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture


def isolated():
    if os.getenv("COURSE_AT03_TEST_PG") != "1" or not DSN:
        return False
    url = urlsplit(DSN)
    return (url.scheme == "postgresql" and url.hostname == "127.0.0.1" and url.port == 19869
            and url.path == "/companion_memory" and url.username == "companion_memory"
            and bool(url.password) and not url.query and not url.fragment)


@pytest.mark.skipif(not isolated(), reason="requires explicitly isolated Memory PG on 19869")
class TestAT03MemoryRaces(MemoryEventFixture):
    parallel = False
    def _student(self, n, text):
        source = "student-" + str(n)
        self.post(self.path + "/events", {
            "write_ref": self.session["write_ref"], "policy_epoch": self.session["stamp"]["policy_epoch"],
            "branch_rev": self.session["stamp"]["branch_rev"],
            "event": {"meta": {"event_id": source, "turn_id": source, "source_id": source, "source_rev": 1,
                               "speaker": "user", "role": "user", "origin": "conversation", "at": self.at,
                               "modality": "text"},
                      "data": {"kind": "message", "stage": "final_input", "text": text}}}, source)

    def setUp(self):
        super().setUp()
        with psycopg.connect(DSN) as db:
            db.execute("""UPDATE applications SET config_revision=2,config=config||
                '{\"agent_actions\":true,\"semantic_search\":true}'::jsonb WHERE app_id=%s""", (self.token,))
        self.session = self.open("at03")
        self.path = "/sessions/" + self.session["session_id"]
        self._student(1, "Я играю на скрипке.")

    def version(self):
        with psycopg.connect(DSN) as db:
            return db.execute("SELECT version FROM memory_subject_versions WHERE app_id=%s AND tenant_id='test' AND user_id='user'",
                              (self.token,)).fetchone()[0]

    def read(self, status=200):
        return self.post(self.path + "/course-context", {"query": "На чём я играю?", "tokens": 1024},
                         "at03-read", status)

    def search(self, action, status):
        from services.memory import course_context
        capture = course_context.capture
        captured = Event()
        def after_capture(*args, **kwargs):
            result = capture(*args, **kwargs)
            captured.set()
            return result
        def after_barrier(*args, **kwargs):
            if self.parallel:
                self.assertTrue(captured.wait(15), "capture barrier timed out")
            return action(*args, **kwargs)
        with (patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1",
                         MEMORY_COURSE_PARALLEL_READ=str(int(self.parallel)), COURSES_CONTEXT_TIMEOUT="15"),
              patch("services.memory.course_context.capture", side_effect=after_capture),
              patch("services.memory.course_read.Hindsight.recall_document_ids", side_effect=after_barrier) as search):
            result = self.read(status)
            self.assertEqual(search.call_count, 1)
            return result

    def test_rewind_during_search(self):
        def rewind(*_):
            self.post(self.path + "/commands", {"op": "rewind", "if_version": self.version(),
                      "keep_through_seq": 0}, "rewind")
            return ["stale-document"]
        self.assertEqual(self.search(rewind, 409)["code"], "stale_context")

    def test_policy_revoked_during_search(self):
        def disable(*_):
            self.post(self.path + "/commands", {"op": "set_policy", "policy_ref": "off",
                      "if_version": self.version()}, "disable")
            return ["stale-document"]
        self.assertEqual(self.search(disable, 403)["code"], "forbidden")

    def test_source_revoked_during_search(self):
        def revoke(*_):
            self.revoke(["student-1"])
            return ["stale-document"]
        packet = self.search(revoke, 409 if self.parallel else 200)
        if self.parallel:
            self.assertEqual(packet["code"], "stale_context")
            packet = self.search(lambda *_: [], 200)
        self.assertFalse(any(f["field"] == "music.instrument" for f in packet["facts"]))
        with psycopg.connect(DSN) as db:
            refs = db.execute("SELECT source_id FROM memory_context_packet_sources WHERE packet_id=%s",
                              (packet["packet_id"],)).fetchall()
            self.assertFalse(refs)

    def test_profile_expires_during_search(self):
        scope = (self.token, "test", "user", "character")
        stamp = (self.version(), self.session["stamp"]["policy_epoch"], self.session["stamp"]["branch_rev"])
        profile = SimpleNamespace(scope=scope, stamp=stamp, expires=datetime.now(UTC) + timedelta(minutes=1))
        def expire(*_):
            profile.expires = datetime.now(UTC) - timedelta(seconds=1)
            return []
        with patch("services.memory.course_context.capture", return_value=profile):
            self.assertEqual(self.search(expire, 409)["code"], "stale_context")

    def test_expired_packet_cannot_authorize_turn(self):
        packet = self.search(lambda *_: [], 200)
        self.assertEqual(packet["coverage"]["semantic"], "empty")
        with psycopg.connect(DSN) as db:
            db.execute("UPDATE memory_context_packets SET as_of=clock_timestamp()-interval '2 seconds', "
                       "expires_at=clock_timestamp()-interval '1 second' WHERE packet_id=%s",
                       (packet["packet_id"],))
        result = self.post(self.path + "/turn-inputs", {"packet_id": packet["packet_id"], "turn_id": "course"},
                           "expired", 409)
        self.assertEqual(result["code"], "stale_context")


@pytest.mark.skipif(not isolated(), reason="requires explicitly isolated Memory PG on 19869")
class TestAT03ParallelMemoryRaces(TestAT03MemoryRaces):
    # Search mutation runs only after the actual capture has returned.
    parallel = True
