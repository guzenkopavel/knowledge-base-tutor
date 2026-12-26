"""Course.v1 synthetic contracts and journal replay prior to Hindsight."""

import os
import unittest
from unittest.mock import Mock, patch

import psycopg

from services.common.tests.test_memory_revocations_integration import (
    DSN,
    MemoryEventFixture,
)
from services.memory.course_context import _facts, project
from services.memory.window_supersession import _pairs


class ReconcileOrder(unittest.TestCase):
    def test_profile_read_timeout_is_bounded_and_opt_in(self):
        from services.memory.profile_source_baseline import _read_timeout

        for value in ("0", "100", "invalid", "nan", "-1", "inf"):
            with patch.dict(os.environ, MEMORY_PROFILE_BASELINE_TIMEOUT=value):
                self.assertEqual(_read_timeout(), 1.0)
        with patch.dict(os.environ, MEMORY_PROFILE_BASELINE_TIMEOUT="8"):
            self.assertEqual(_read_timeout(), 8.0)

    def test_unresolved_decision_is_terminal_on_replay(self):
        from contextlib import nullcontext

        from services.memory import window_supersession as worker

        db = Mock()
        db.transaction.return_value = nullcontext()
        config = ({"profile_extraction": {"supersede_fields": ["music.instrument"]}},)
        db.execute.return_value.fetchone.side_effect = [config, None, config, (1,)]
        snapshot = {"window": "w", "scope": ("app", "t", "u", "p")}
        with (
            patch.object(worker, "_guard"),
            patch.object(worker, "_deliver_pending"),
            patch.object(worker, "_reconcile_one", return_value=False) as decide,
        ):
            for _ in range(2):
                worker.reconcile_window(db, snapshot, "lease", Mock())
        decide.assert_called_once()
        self.assertTrue(
            any(
                "INSERT INTO memory_window_review_receipts" in c.args[0]
                for c in db.execute.call_args_list
            )
        )

    def test_older_window_ready_last(self):
        db = Mock()
        db.execute.return_value.fetchall.return_value = [
            ("a", "field", "s1", "w1", 1, "first", 1),
            ("b", "field", "s2", "w2", 2, "second", 1),
        ]
        older = {
            "window": "w1",
            "scope": ("app", "demo", "user", "agent"),
            "sources": [{"id": "s1", "text": "old"}],
        }
        newer = {
            "window": "w2",
            "scope": older["scope"],
            "sources": [{"id": "s2", "text": "instead of old use new"}],
        }
        items = [
            {
                "claim_id": x,
                "state": "disputed",
                "basis_type": "memory",
                "qualifier": {},
                "revision": 1,
                "fact": {"field": "field", "value": t},
            }
            for x, t in [("a", "old"), ("b", "new")]
        ]
        with (
            patch("services.memory.window_supersession.capture", return_value=newer),
            patch(
                "services.memory.window_supersession.owner_pages",
                return_value=[(2, items)],
            ),
        ):
            pair = list(_pairs(db, older, ["field"]))
            self.assertEqual(pair[0][1:4], (newer, "a", "b"))
            self.assertEqual(pair[0][4]["later"], [newer["sources"][0]["text"]])


class ReadModel(unittest.TestCase):
    def test_mixed_scopes_and_versions(self):
        rows = []

        def add(text, role="user", event="m", portion=None):
            uid = "s" + str(len(rows))
            rows.append(
                (
                    uid,
                    1,
                    {
                        "meta": {"event_id": event, "role": role},
                        "data": {"kind": "message", "text": text},
                    },
                    "s",
                    uid,
                )
            )
            if role == "agent" and portion != 0:
                rows.append(
                    (
                        "d" + uid,
                        1,
                        {
                            "meta": {},
                            "data": {
                                "kind": "delivery",
                                "target": {"id": uid, "rev": 1},
                                "confirmed": "played",
                                "prefix_chars": portion or len(text),
                            },
                        },
                        "s",
                        uid,
                    )
                )

        def read(scene=""):
            return project(rows, scene, set(), [], None, 1024, "Что ты обещал?")

        add("Я играю на скрипке. Объясняй на русском, давай один пример")
        add("После задания дам один пример", "agent")
        add(
            "Я оговорился, играю на альте, а не на скрипке. Вместо одного примера давай два коротких"
        )
        add("После проверки дам два коротких примера", "agent")
        add("Дам три примера", "agent", portion=0)
        add("Дам три примера", "agent", portion=3)
        from services.common.course_units import unit_id, unit_tag

        promise = read()["commitments"][0]

        def example(n, event):
            return "unit." + unit_tag(unit_id(promise["id"], 1, n)) + "." + event

        add("Первый", "agent", example(1, "a"))
        add("Первый", "agent", example(1, "b"))
        add("Второй", "agent", "fragment.two")
        p = read()
        self.assertEqual([x["fulfilled"] for x in p["commitments"]], [1, 0])
        self.assertEqual([x["promised"] for x in p["commitments"]], [2, 1])
        self.assertNotIn("скрипке", str(p["facts"]))
        self.assertEqual(
            {x["value"] for x in p["facts"]}, {"альте", "два коротких", "русском"}
        )
        add("Второй", "agent", example(2, "a"))
        self.assertEqual(read()["commitments"][0]["fulfilled"], 2)
        self.assertFalse(read("game")["facts"] or read("game")["commitments"])
        rows[:] = [r for r in rows if r[0] != promise["delivery"]["id"]]
        self.assertEqual([c["fulfilled"] for c in read()["commitments"]], [0])
        add("Теперь я также играю на гитаре")
        add("Я также играю на флейте. Теперь объясняй на английском.")
        self.assertEqual(
            {f["value"] for f in read()["facts"] if f["field"] == "music.instrument"},
            {"альте", "гитаре", "флейте"},
        )
        add("Я больше не играю на флейте")
        self.assertEqual(
            {f["value"] for f in read()["facts"] if f["field"] == "music.instrument"},
            {"альте", "гитаре"},
        )
        self.assertFalse(read()["disputed"])
        add("Я оговорился, играю на скрипке, а не на альте")
        self.assertEqual(
            {f["value"] for f in read()["facts"] if f["field"] == "music.instrument"},
            {"скрипке", "гитаре"},
        )
        add("Я ошибся. Я играю на альте.")
        self.assertEqual(
            {f["value"] for f in read()["facts"] if f["field"] == "music.instrument"},
            {"альте"},
        )
        add("Я играю на трубе")
        self.assertEqual(read()["disputed"], ["music.instrument"])
        self.assertFalse(any(f["field"] == "music.instrument" for f in read()["facts"]))


@unittest.skipUnless(DSN, "requires disposable PostgreSQL")
class Revoke(MemoryEventFixture):
    def _speaker_remove(self, role="user"):
        with psycopg.connect(DSN) as db:
            db.execute(
                "DELETE FROM memory_speaker_grants WHERE app_id=%s AND principal='backend' AND role=%s",
                (self.token, role),
            )

    def _speaker_restore(self, role="user"):
        with psycopg.connect(DSN) as db:
            db.execute(
                """INSERT INTO memory_speaker_grants
                (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker)
                VALUES (%s,'test','backend','user','character','web','private','','main',%s,%s)""",
                (self.token, role, "user" if role == "user" else "app"),
            )

    def test_course_speaker_revocation_and_regrant(self):
        from services.memory.events import StaleContext
        from services.memory.gateway_capture import advance_packet

        self._enable_course()
        self._student(0, "I play violin.")
        path = self.path + "/course-context"
        packet = self.post(path, {"query": "What instrument?"}, "initial")
        check = {"packet_id": packet["packet_id"], "turn_id": "course"}
        self.post(self.path + "/turn-inputs", check, "valid")
        with psycopg.connect(DSN) as db:
            with self.assertRaises(StaleContext):
                advance_packet(db, packet["packet_id"])
        self._speaker_remove()
        self.post(self.path + "/turn-inputs", check, "revoked", 409)
        self._speaker_restore()
        self.post(self.path + "/turn-inputs", check, "regranted", 409)
        fresh = self.post(path, {"query": "What instrument?"}, "fresh")
        self.post(self.path + "/turn-inputs", {**check, "packet_id": fresh["packet_id"]}, "fresh-ok")

        # Ordinary context packets keep their original fingerprint and may
        # still be advanced by the gateway.
        ordinary = self.post(self.path + "/context", {
            "turn_id": "chat", "purpose": "direct_answer",
            "budget": {"tokens": 1024, "encoding": "o200k_base"},
        }, "ordinary")
        with psycopg.connect(DSN) as db:
            derived = advance_packet(db, ordinary["packet_id"])
        self.post(self.path + "/turn-inputs", {"packet_id": derived, "turn_id": "chat"}, "derived")

    def test_course_speaker_rechecked_after_cold_wait_before_search(self):
        self._enable_course()
        with psycopg.connect(DSN) as db:
            db.execute("""UPDATE applications SET config_revision=3,
              config=config||'{"semantic_search":true}'::jsonb WHERE app_id=%s""", (self.token,))

        def wait(*args, **kwargs):
            self._speaker_remove()
            self._speaker_restore()
            return True

        with (
            patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1",
                       MEMORY_COURSE_COLD_BANK_WAIT="1", MEMORY_ENGINE_WAKEUP="1"),
            patch("services.memory.course_context.wait_for_bank", side_effect=wait) as waiting,
            patch("services.memory.course_read.Hindsight.recall_document_ids") as search,
        ):
            self.post(self.path + "/course-context", {"query": "Read"}, "cold-race", 409)
        waiting.assert_called_once()
        search.assert_not_called()

    def test_course_profile_rechecks_speaker_after_owner_read(self):
        from types import SimpleNamespace

        from services.common.identity import PostgresCredentialRegistry
        from services.memory import profile_projection_client as profile
        from services.memory.events import StaleContext

        self._enable_course()
        packet = self.post(self.path + "/course-context", {"query": "Read"}, "profile")
        identity = PostgresCredentialRegistry(lambda: psycopg.connect(DSN)).authenticate("Bearer " + self.token)
        with psycopg.connect(DSN) as db:
            db.execute("""UPDATE memory_context_packets SET profile_request='{}',profile_snapshot='snapshot',
              profile_version=0,profile_dictionary=1,profile_value_hash=%s WHERE packet_id=%s""",
              (b"h", packet["packet_id"]))

        def fetch(*args, **kwargs):
            self._speaker_remove()
            self._speaker_restore()
            return SimpleNamespace(version=0, dictionary=1, value_hash=b"h", features=[])

        with patch.object(profile, "fetch", side_effect=fetch) as owner_read, psycopg.connect(DSN, autocommit=True) as db:
            with self.assertRaises(StaleContext):
                profile.revalidate_packet(db, identity, self.session["session_id"], packet["packet_id"])
        owner_read.assert_called_once()

    def test_course_own_delivery_rejects_replaced_speaker(self):
        self._enable_course()
        path = self.path + "/course-context"
        packet = self.post(path, {"query": "Read"}, "initial")
        target = self.append("answer", data={"kind": "message", "stage": "generated", "text": "Hello"})
        self.append("shown", data={"kind": "delivery", "confirmed": "shown", "prefix_chars": 5,
                                   "target": target["source"]})
        self.append("end", data={"kind": "turn_end"})
        body = {"query": "Check delivery", "recheck": {
            "packet_id": packet["packet_id"], "source_id": target["source"]["id"], "proof_only": True,
        }}
        renewed = self.post(path, body, "renew")
        self._speaker_remove("agent")
        self._speaker_restore("agent")
        self.post(path, body, "replaced", 409)
        self.post(self.path + "/turn-inputs", {"packet_id": renewed["packet_id"], "turn_id": "course"}, "late", 409)

    def test_course_speaker_insert_during_selection_is_not_issued(self):
        from services.memory import course_context as course

        self._enable_course()
        self._student(0, "I play violin.")
        self._speaker_remove()
        original_fp, original_project = course.course_grant_fingerprint, course.project
        calls, selected = [], []

        def fingerprint(*args):
            result = original_fp(*args)
            calls.append(result)
            if len(calls) == 2:
                self._speaker_restore()
            return result

        def project_rows(rows, *args, **kwargs):
            selected.extend(rows)
            return original_project(rows, *args, **kwargs)

        with (patch.object(course, "course_grant_fingerprint", side_effect=fingerprint),
              patch.object(course, "project", side_effect=project_rows)):
            self.post(self.path + "/course-context", {"query": "What instrument?"}, "phantom", 409)
        self.assertTrue(selected)
        self.assertGreaterEqual(len(calls), 3)

    def _enable_course(self):
        with psycopg.connect(DSN) as db:
            db.execute(
                """UPDATE applications SET config_revision=2,config=config||'{"agent_actions":true}'::jsonb WHERE app_id=%s""",
                (self.token,),
            )
        self.session = self.open("long")
        self.path = "/sessions/" + self.session["session_id"]

    def _student(self, n, text):
        source = "student-" + str(n)
        self.post(
            self.path + "/events",
            {
                "write_ref": self.session["write_ref"],
                "policy_epoch": self.session["stamp"]["policy_epoch"],
                "branch_rev": self.session["stamp"]["branch_rev"],
                "event": {
                    "meta": {
                        "event_id": source,
                        "turn_id": source,
                        "source_id": source,
                        "source_rev": 1,
                        "speaker": "user",
                        "role": "user",
                        "origin": "conversation",
                        "at": self.at,
                        "modality": "text",
                    },
                    "data": {"kind": "message", "stage": "final_input", "text": text},
                },
            },
            source,
        )

    def _refs(self, pid):
        with psycopg.connect(DSN) as db:
            return {
                r[0]
                for r in db.execute(
                    "SELECT source_id FROM memory_context_packet_sources WHERE packet_id=%s",
                    (pid,),
                )
            }

    def test_renew_frozen_long_projection(self):
        self._enable_course()
        path = self.path + "/course-context"
        self._student(0, "Я играю на скрипке")
        self._student(1, "Some long text. " * 400)
        short = self.post(path, {"query": "Music"}, "short")
        self.assertTrue(short["omitted"])
        for n in range(2, 74):
            self._student(n, "Short statement " + str(n))
        long = self.post(path, {"query": "Music", "tokens": 4096}, "long")
        self.assertTrue(long["omitted"])
        self.assertEqual(long["facts"][0]["value"], "скрипке")
        self.assertLessEqual(len(self._refs(long["packet_id"])), 66)
        small = self.post(path, {"query": "Music"}, "small")
        target = self.append(
            "reply", data={"kind": "message", "stage": "generated", "text": "Hello!"}
        )
        self.append(
            "delivery",
            data={
                "kind": "delivery",
                "confirmed": "shown",
                "prefix_chars": 6,
                "target": target["source"],
            },
        )
        self.append("end", data={"kind": "turn_end"})
        for original in [long, small]:
            pid = original["packet_id"]
            body = {
                "query": "Check delivery",
                "recheck": {
                    "packet_id": pid,
                    "source_id": target["source"]["id"],
                    "proof_only": True,
                },
            }
            for repeat in ("first", "replay"):
                proof = self.post(path, body, pid + repeat)
                self.assertEqual(proof["renewed_from"], pid)
                self.assertFalse(proof["history"] or proof["facts"])
                self.assertEqual(self._refs(proof["packet_id"]), self._refs(pid))
                self.post(
                    self.path + "/turn-inputs",
                    {"packet_id": proof["packet_id"], "turn_id": "course"},
                    pid + repeat + "ok",
                )
        self.revoke(["student-0"])
        self.post(path, body, "revoked", 409)
        self.post(
            self.path + "/turn-inputs",
            {"packet_id": proof["packet_id"], "turn_id": "course"},
            "late",
            409,
        )

    @unittest.skipUnless(
        os.getenv("COURSE_PROJECTION_BENCH") == "1", "opt-in synthetic scale check"
    )
    def test_candidate_volume(self):
        from time import perf_counter

        self._enable_course()
        for n in range(1, 1001):
            self._student(n, "Short statement " + str(n))
            if n not in (10, 100, 1000):
                continue
            elapsed = []
            for sample in range(21):
                start = perf_counter()
                packet = self.post(
                    self.path + "/course-context",
                    {"query": "Read", "tokens": 4096},
                    f"ctx-{n}-{sample}",
                )
                if sample:
                    elapsed.append((perf_counter() - start) * 1000)
            refs = len(self._refs(packet["packet_id"]))
            self.assertEqual(refs, min(n, 65))
            print(
                f"turns={n} references={refs} warm_p95_ms={sorted(elapsed)[18]:.1f}",
                flush=True,
            )

    def test_own_delivery_recheck(self):
        with psycopg.connect(DSN) as db:
            db.execute(
                """UPDATE applications SET config_revision=2,config=config||'{"agent_actions":true,"semantic_search":true}'::jsonb WHERE app_id=%s""",
                (self.token,),
            )
        self.session = self.open("pilot")
        self.path = "/sessions/" + self.session["session_id"]
        self.append("student")
        path = self.path + "/course-context"
        with (
            patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1"),
            patch(
                "services.memory.course_read.Hindsight.recall_document_ids",
                return_value=[],
            ) as search,
        ):
            initial = self.post(path, {"query": "Test scope"}, "before")
            target = self.append(
                "reply",
                data={"kind": "message", "stage": "generated", "text": "Hello!"},
            )
            self.append(
                "delivery",
                data={
                    "kind": "delivery",
                    "confirmed": "shown",
                    "prefix_chars": 6,
                    "target": target["source"],
                },
            )
            ref = {
                "packet_id": initial["packet_id"],
                "source_id": target["source"]["id"],
            }
            body = {"query": "Check delivery", "recheck": ref, "tokens": 4096}
            self.post(path, body, "early", 409)
            self.append("end", data={"kind": "turn_end"})
            self.post(
                path, dict(body, recheck=dict(ref, source_id="other")), "wrong", 409
            )
            self.post(
                "/sessions/" + self.open("other")["session_id"] + "/course-context",
                body,
                "cross",
                409,
            )
            packet = self.post(path, body, "ok")
            self.assertFalse(packet["omitted"])
            self.assertEqual(len(packet["history"]), len(initial["history"]) + 1)
            self.assertEqual(packet["coverage"]["semantic"], "disabled")
            search.assert_called_once()
            self.post(
                self.path + "/turn-inputs",
                {"packet_id": packet["packet_id"], "turn_id": "course"},
                "check",
            )
            self.revoke(["delivery"])
            self.post(path, body, "stale", 409)

    def test_short_truncation_and_permission_renewal(self):
        self._enable_course()
        self._student(1, "Some long text. " * 400)
        path = self.path + "/course-context"
        packet = self.post(path, {"query": "Practice"}, "context")
        self.assertTrue(packet["omitted"])
        target = self.append(
            "reply", data={"kind": "message", "stage": "generated", "text": "Hello!"}
        )
        self.append(
            "full",
            data={
                "kind": "delivery",
                "confirmed": "played",
                "prefix_chars": 6,
                "target": target["source"],
            },
        )
        self.append("end", data={"kind": "turn_end"})
        ref = {
            "packet_id": packet["packet_id"],
            "source_id": target["source"]["id"],
            "proof_only": True,
        }
        body = {"query": "Check delivery", "recheck": ref}
        self.assertEqual(
            self.post(path, body, "renewed")["renewed_from"], packet["packet_id"]
        )
        with psycopg.connect(DSN) as db:
            db.execute(
                "UPDATE memory_context_packets SET source_manifest_complete=false WHERE packet_id=%s",
                (packet["packet_id"],),
            )
        self.post(path, body, "incomplete", 409)

    def test_selective_delivery_revocation_never_reassigns_examples(self):
        from services.common.course_units import unit_id, unit_tag

        self._enable_course()

        def message(name, text):
            return self.append(
                name, data={"kind": "message", "stage": "generated", "text": text}
            )["source"]

        def show(name, source, length):
            self.append(
                name,
                data={
                    "kind": "delivery",
                    "confirmed": "played",
                    "prefix_chars": length,
                    "target": source,
                },
            )

        first = "Дам один пример"
        second = "Дам два примера"
        a, b = message("promiseA", first), message("promiseB", second)
        show("showA", a, len(first))
        show("partB", b, 4)
        show("showB", b, len(second))
        one = "unit." + unit_tag(unit_id(b["id"], b["rev"], 1)) + "."
        for example in ("first", "repeat"):
            source = message(one + example, "Example")
            show("played-" + example, source, 7)

        def counts():
            packet = self.post(
                self.path + "/course-context", {"query": "Practice"}, "read"
            )
            return [(c["promised"], c["fulfilled"]) for c in packet["commitments"]]

        self.assertEqual(counts(), [(2, 1), (1, 0)])
        self.revoke(["showB"])
        self.assertEqual(counts(), [(1, 0)])
        show("lateB", b, len(second))
        self.assertEqual(counts(), [(2, 1), (1, 0)])

    def test_parallel_profile_observation_may_advance_subject_version(self):
        from datetime import UTC, datetime, timedelta
        from services.memory.profile_projection_client import Projection

        with psycopg.connect(DSN) as db:
            db.execute(
                """UPDATE applications SET config_revision=2,config=config||
                '{"agent_actions":true,"semantic_search":true,"profile_integration":true}'::jsonb
                WHERE app_id=%s""", (self.token,),
            )
        self.session = self.open("profile")
        self.path = "/sessions/" + self.session["session_id"]

        def profile(scope, stamp, body, **kwargs):
            return Projection(scope, stamp, body, "snapshot", 1, 1,
                              datetime.now(UTC) + timedelta(minutes=1), (), b"hash")

        def read(key):
            return self.post(self.path + "/course-context",
                             {"query": "Что известно?", "tokens": 1024}, key)

        with (patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1",
                         MEMORY_COURSE_PARALLEL_READ="1", COURSES_CONTEXT_TIMEOUT="15"),
              patch("services.memory.profile_projection_client.fetch", side_effect=profile),
              patch("services.memory.course_read.Hindsight.recall_document_ids", return_value=[])):
            first = read("profile-first")
            second = read("profile-second")
            self.assertEqual(first["coverage"]["semantic"], "empty")
            self.assertEqual(first["facts"], second["facts"])
            with psycopg.connect(DSN) as db:
                version = db.execute(
                    "SELECT version FROM memory_subject_versions WHERE app_id=%s",
                    (self.token,),
                ).fetchone()[0]
                observed = db.execute(
                    "SELECT profile_version FROM memory_profile_observations WHERE app_id=%s",
                    (self.token,),
                ).fetchall()
            self.assertEqual(version, 1)
            self.assertEqual(observed, [(1,)])

    def test_parallel_read_discards_correction_during_search(self):
        from threading import Event, get_ident

        with psycopg.connect(DSN) as db:
            db.execute(
                """UPDATE applications SET config_revision=2,config=config||'{"agent_actions":true,"semantic_search":true}'::jsonb WHERE app_id=%s""",
                (self.token,),
            )
        self.session = self.open("course")
        self.path = "/sessions/" + self.session["session_id"]
        self._student(1, "Я играю на скрипке.")
        running, captured = Event(), Event()
        threads = []

        def recall(bank, query):
            threads.append(get_ident())
            running.set()
            self.assertTrue(captured.wait(15))
            # A normal journal append on an independent connection while
            # capture has returned, before the search result can be used.
            self._student(2, "Я оговорился, я играю на альте, а не на скрипке.")
            return []

        def capture(*args, **kwargs):
            self.assertTrue(running.wait(15))
            self.assertNotEqual(get_ident(), threads[0])
            captured.set()

        def read(key, status=200):
            return self.post(self.path + "/course-context",
                             {"query": "На чём я играю?", "tokens": 1024}, key, status)

        with patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1",
                        MEMORY_COURSE_PARALLEL_READ="1", COURSES_CONTEXT_TIMEOUT="60"):
            with (patch("services.memory.course_read.Hindsight.recall_document_ids", side_effect=recall),
                  patch("services.memory.course_context.capture", side_effect=capture)):
                read("race", 409)
                self.assertEqual(len(threads), 1)
            with patch("services.memory.course_read.Hindsight.recall_document_ids", return_value=[]):
                packet = read("corrected")
                self.assertEqual(packet["coverage"]["semantic"], "empty")
                self.assertEqual([item["value"] for item in packet["facts"]
                                  if item["field"] == "music.instrument"], ["альте"])
                with patch.dict(os.environ, MEMORY_COURSE_PARALLEL_READ="0"):
                    serial = read("serial")
                for field in ("facts", "history", "commitments", "disputed", "coverage"):
                    self.assertEqual(packet[field], serial[field])

    def test_semantic_first_read_and_revoke(self):
        with psycopg.connect(DSN) as db:
            db.execute(
                """UPDATE applications SET config_revision=2,config=config||'{"agent_actions":true,"semantic_search":true}'::jsonb WHERE app_id=%s""",
                (self.token,),
            )
        self.session = self.open("after")
        self.path = "/sessions/" + self.session["session_id"]
        self.append("source")
        target = self.append(
            "promise",
            data={"kind": "message", "stage": "generated", "text": "Дам два примера"},
        )
        self.append(
            "delivery",
            data={
                "kind": "delivery",
                "confirmed": "shown",
                "prefix_chars": 15,
                "target": target["source"],
            },
        )
        path = "/sessions/" + self.open("empty")["session_id"]

        def read():
            return self.post(
                path + "/course-context",
                {"query": "Что ты обещал?", "tokens": 1024},
                "read",
            )

        with (
            patch.dict(os.environ, HINDSIGHT_API_URL="http://127.0.0.1:1"),
            patch(
                "services.memory.course_read.Hindsight.recall_document_ids",
                side_effect=ValueError(),
            ) as search,
        ):
            p = read()
            search.assert_called_once()
            self.assertEqual(p["coverage"]["semantic"], "unavailable")
            self.assertEqual(p["commitments"][0]["promised"], 2)
            self.revoke(["delivery"])
            self.post(
                path + "/turn-inputs",
                {"packet_id": p["packet_id"], "turn_id": "course"},
                "check",
                409,
            )
            self.assertFalse(read()["commitments"])


class ExplicitCorrection(unittest.TestCase):
    def test_no_role_report_or_hypothetical_in_fast_path(self):
        for text in (
            "Мой друг сказал, что я играю на скрипке",
            "Я не играю на скрипке",
            "Я играю на флейте?",
            "Представь, что меня зовут Коля",
            'Translate "I play the violin"',
            "Может, я играю на скрипке",
            "Я играю наушниками",
            "I would say I play the violin",
        ):
            self.assertFalse(list(_facts(text)), text)
        for text, value in (
            ("Я ошиблась, я играю на альте, а не на скрипке.", "альте"),
            ("I misspoke, I play the viola, not the violin.", "viola"),
        ):
            self.assertEqual(list(_facts(text)), [("music.instrument", value)])

    def test_allow_only_the_positive_span(self):
        from services.memory.profile_extraction import normalize_candidates

        fields = [
            {
                "field": "music.instrument",
                "value_type": "string",
                "purpose": "fact",
                "allowed_values": [],
            }
        ]

        def parse(text, value):
            start = text.index(value)
            return normalize_candidates(
                text,
                [
                    {
                        "field": "music.instrument",
                        "kind": "stated_fact",
                        "value": value,
                        "start": start,
                        "end": start + len(value),
                    }
                ],
                fields,
            )

        good = "Я оговорился, играю на альте, а не на скрипке. Вместо одного примера давай два коротких"
        self.assertTrue(parse(good, "альте"))
        for text, word in [
            (good, "скрипке"),
            (good, "коротких"),
            (good + "?", "альте"),
            (good.replace("играю", "друг играет"), "альте"),
            (good.replace("играю", "не играю"), "альте"),
        ]:
            with self.assertRaises(ValueError):
                parse(text, word)
