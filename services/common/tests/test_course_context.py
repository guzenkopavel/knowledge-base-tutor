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
        add("Первый", "agent", "unit.one.a")
        add("Первый", "agent", "unit.one.b")
        add("Второй", "agent", "fragment.two")
        p = read()
        self.assertEqual([x["fulfilled"] for x in p["commitments"]], [1, 0])
        self.assertEqual([x["promised"] for x in p["commitments"]], [2, 1])
        self.assertNotIn("скрипке", str(p["facts"]))
        self.assertEqual(
            {x["value"] for x in p["facts"]}, {"альте", "два коротких", "русском"}
        )
        add("Второй", "agent", "unit.two.a")
        self.assertEqual(read()["commitments"][0]["fulfilled"], 2)
        self.assertFalse(read("game")["facts"] or read("game")["commitments"])
        add("Я также играю на гитаре")
        self.assertFalse(read()["disputed"])
        add("Я играю на трубе")
        self.assertEqual(read()["disputed"], ["music.instrument"])
        self.assertFalse(any(f["field"] == "music.instrument" for f in read()["facts"]))


@unittest.skipUnless(DSN, "requires disposable PostgreSQL")
class Revoke(MemoryEventFixture):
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
                "services.memory.course_context.Hindsight.recall_document_ids",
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
                "services.memory.course_context.Hindsight.recall_document_ids",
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
