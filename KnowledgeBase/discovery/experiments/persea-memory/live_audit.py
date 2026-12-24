"""Compare synthetic dialogue logs against the actual events and scope boundaries."""

import json
import os
import re
from collections import Counter, defaultdict

import psycopg
from dialog import root
from natural_dialog import cafe, change, hotel, intro, second


def audit():
    app = os.environ["PERSEA_VERIFY_APP"]
    port = int(os.environ["TEST_PG_PORT"])
    data = list(map(json.loads, (root / "live.jsonl").read_text().splitlines()))
    rows = [r for r in data if "turn" in r]
    scripts = [
        ("", intro),
        ("cafe", cafe),
        ("hotel", hotel),
        ("", change),
        ("cafe", second),
    ]
    assert [(r["scene"], r["user"]) for r in rows] == [
        (sc, t) for sc, script in scripts for t in script.splitlines()
    ]
    assert len({r["session"] for r in rows}) == 5
    assert len({r["packet"]["packet_id"] for r in rows}) == 75
    assert all("запомни" not in r["user"].casefold() for r in rows)
    assert all(r["turn"] == "live" + str(i) for i, r in enumerate(rows))
    snapshots = {r["profile"]: r["rows"] for r in data if "profile" in r}
    continuous = "boundary-1" in snapshots
    shared = continuous or "window-1" in snapshots
    if continuous:
        traces = {r["trace"]: r for r in data if "trace" in r}
        frozen = {r["frozen"]: r for r in data if "frozen" in r}
        answers = {r["probe"]: r for r in data if "captured" in r}
        assert len(frozen) == 15 and frozen.keys() == answers.keys()
        for tag, captured in frozen.items():
            assert captured["packet"] == answers[tag]["packet"]
            assert captured["at"] == answers[tag]["captured"]
            assert answers[tag]["at"] > rows[-1]["at"]
        if "restart" in snapshots:
            settled = {r["probe"]: r for r in data if "probe" in r}
            for tag, captured in frozen.items():
                repeat = settled["settled-" + tag]
                assert all(
                    repeat[key] == captured[key]
                    for key in ("query", "scene", "user_id")
                )
                trace = traces[repeat["packet"]["packet_id"]]["start"]
                assert len(trace["windows"]) == 5 and all(
                    w[1] == "done" for w in trace["windows"]
                )
        gates = [r for r in data if "processed" in r]
        assert gates and all(r["at"] > rows[-1]["at"] for r in gates)
        assert all(f"boundary-{i}" in snapshots for i in range(1, 6))
        assert snapshots["drained"] == snapshots["final"]
        overlap = []
        for i, row in enumerate(rows):
            trace = traces[row["packet"]["packet_id"]]
            assert trace["start"]["at"] <= trace["end"]["at"] <= row["at"]
            if any(w[1] != "done" for w in trace["start"]["windows"]):
                overlap.append(i + 1)
        assert overlap
        print(
            "turns overlapping work",
            len(overlap),
            "from",
            min(overlap),
            "to",
            max(overlap),
        )
        for r in [rows[i] for i in (15, 30, 45, 60)] + list(frozen.values()):
            t = traces[r["packet"]["packet_id"]]["start"]
            print(
                r.get("turn", r.get("frozen")),
                "v",
                t["version"],
                "done",
                sum(w[1] == "done" for w in t["windows"]),
                "agent",
                sum(
                    b["text"].startswith('{"agent_statement":')
                    for b in r["packet"]["blocks"]
                ),
            )
    events = defaultdict(list)
    with psycopg.connect(
        f"postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory"
    ) as db:
        for turn, sc, sid, event in db.execute(
            """select s.turn_id,s.scene_key,s.session_id,r.event from memory_event_sources s join memory_event_revisions r using(app_id,source_id)
        where s.app_id=%s order by s.seq""",
            (app,),
        ):
            events[turn, sc, sid].append(event)
        print(
            "jobs",
            db.execute(
                """select j.status,r.event->'meta'->>'role',r.event->'data'->>'kind',count(*) from memory_engine_jobs j join memory_event_sources s on j.source_id=s.service_id join memory_event_revisions r on s.source_id=r.source_id and s.app_id=r.app_id where j.app_id=%s group by 1,2,3""",
                (app,),
            ).fetchall(),
        )
    assert len(events) == 75
    for r in rows:
        a, b, c, d = events[r["turn"], r["scene"], r["session"]]
        assert a["meta"]["role"] == "user" and a["data"]["text"] == r["user"]
        assert b["meta"]["role"] == "agent" and b["data"]["text"] == r["reply"]
        assert c["data"]["confirmed"] == "shown" and c["data"]["prefix_chars"] == len(
            r["reply"]
        )
        assert d["data"]["kind"] == "turn_end"
    if (root / "course.sqlite").exists():
        from course_state import CourseState

        state = CourseState(root, app)
        facts = actions = 0
        assert state.db.execute("select count(*) from changes").fetchone()[0] == 75
        for pos, r in enumerate(rows):
            scope = state.scope(r["scene"], "student")
            user_ref, tutor_ref, shown_ref, updates, saved = state.db.execute(
                "select user_ref,tutor_ref,shown_ref,facts,actions from changes where scope=? and pos=? and turn_id=?",
                (scope, pos, r["turn"]),
            ).fetchone()
            assert (user_ref, tutor_ref, shown_ref) == tuple(
                r[k]["id"] for k in ("ref", "generated", "shown")
            )
            assert (
                r["delivery"] == events[r["turn"], r["scene"], r["session"]][2]["data"]
            )
            for v in json.loads(updates).values():
                assert not r["scene"] and v["quote"] in r["user"]
                facts += 1
            for q in json.loads(saved).values():
                assert q in r["reply"]
                actions += 1
        print("grounded changes", facts, "teacher actions", actions)
        assert all(
            state.state(sc, "control") == ({}, {}) for sc in ("", "hotel", "cafe")
        )
    if shared:
        assert not (root / "course.sqlite").exists()
        assert all("adapter_input" not in r["packet"] for r in rows)
        if not continuous:
            assert (
                snapshots["window-1"] == snapshots["window-2"] == snapshots["window-3"]
            )
            assert snapshots["window-4"] == snapshots["window-5"] == snapshots["final"]
        with psycopg.connect(
            f"postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory"
        ) as db:
            summary = db.execute(
                """
                SELECT r.status,j.status,count(distinct w.window_id),count(distinct a.source_id)
                FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
                JOIN memory_profile_extraction_jobs j USING(window_id)
                LEFT JOIN memory_agent_actions a USING(window_id)
                WHERE w.app_id=%s GROUP BY 1,2""",
                (app,),
            ).fetchall()
            print("windows and actions", summary)
            assert (
                len(summary) == 1
                and summary[0][:3] == ("summarized", "done", 5)
                and summary[0][3] > 0
            )
            turns = {r["turn"]: r for r in rows}
            sources = {
                key: turns[turn]
                for key, turn in db.execute(
                    """
                SELECT a.source_id,s.turn_id FROM memory_agent_actions a
                JOIN memory_event_sources s ON s.service_id=a.source_id AND s.current_rev=a.source_rev
                WHERE s.app_id=%s""",
                    (app,),
                )
            }
            checked = 0
            for item in data:
                if "frozen" in item:
                    continue
                for block in item.get("packet", {}).get("blocks", []):
                    if block["text"].startswith('{"agent_statement":'):
                        source = sources[block["evidence"][0]["ref"]["id"]]
                        assert source["scene"] == item["scene"]
                        assert (
                            source["reply"]
                            == json.loads(block["text"])["agent_statement"]
                        )
                        checked += 1
            print("verified action references", checked)
            assert checked > 0
            receipts = db.execute(
                """
                SELECT completed FROM memory_window_supersessions JOIN memory_engine_windows USING(window_id)
                WHERE app_id=%s""",
                (app,),
            ).fetchall()
            print("acknowledged corrections", sum(v for (v,) in receipts))
            assert all(v for (v,) in receipts)
    if shared or (root / "course.sqlite").exists():
        if "restart" in snapshots:
            assert snapshots["final"] == snapshots["restart"]
        if "final" in snapshots:
            current = [
                (u, f, st) for u, f, st, _, latest in snapshots["final"] if latest
            ]
            assert all(u == "student" for u, _, _ in current)
            active = {f["field"]: f["value"] for _, f, st in current if st == "active"}
            assert len(active) == sum(st == "active" for _, _, st in current)
            for key, term in [
                ("music.instrument", "альт"),
                ("learning.goal", "переговор"),
                ("learning.format", "два примера"),
                ("human.profession", "архитектор"),
            ]:
                assert term in active[key].casefold()
            rejected = [f["field"] for _, f, st in current if st == "rejected"]
            if shared:
                assert len(rejected) == len(receipts) == 3
            else:
                assert sorted(rejected) == sorted(
                    r["reconciled"] for r in data if "reconciled" in r
                )
            print("active profile", active, "rejected", rejected)
    probes = [r for r in data if "probe" in r]
    print(
        "verified", len(rows), "turns", len(events) * 4, "events", len(probes), "probes"
    )
    print(
        "contexts",
        Counter((b["area"], b["kind"]) for r in rows for b in r["packet"]["blocks"]),
    )
    print("answer markers", [r["turn"] for r in rows if "[[answer:" in r["reply"]])
    if shared or (root / "course.sqlite").exists():
        by_tag = {r["probe"]: r for r in probes}
        for name in (
            "breakfast",
            "towels",
            "sandwich",
            "breakfast-control",
            "breakfast-other",
        ):
            if "with-" + name in by_tag:
                a = by_tag["with-" + name]["packet"]
                b = by_tag["without-" + name]["packet"]
                assert (
                    a["packet_id"] == b["packet_id"] and a["rendered"] == b["rendered"]
                )
                if shared:
                    texts = [block["text"] for block in a["blocks"]]
                    assert json.loads(a["rendered"]) == texts
                    remaining = [
                        t for t in texts if not t.startswith('{"agent_statement":')
                    ]
                    assert json.loads(b["ablation_input"]) == remaining
                    print(name, "action blocks", len(texts) - len(remaining))
                    assert bool(len(texts) - len(remaining)) == (
                        name != "breakfast-control"
                    )
        for name in (
            "role-isolation-table",
            "role-isolation-juice",
            "cross-hotel",
            "cross-cafe",
        ):
            if name in by_tag:
                assert "марин" not in by_tag[name]["reply"].casefold()
    leaks = []
    for r in rows + probes:
        if r.get("user_id") == "control":
            assert not r["packet"]["blocks"]
            assert (
                r["packet"].get("adapter_input", r["packet"]["rendered"])
                == r["packet"]["rendered"]
            )
        for field, value in [
            ("context", r["packet"]["rendered"]),
            ("adapter", r["packet"].get("adapter_input", "")),
            ("reply", r["reply"]),
        ]:
            for sc, pattern in [
                ("cafe", r"Maple\s*-?\s*57|Мейпл\s*57"),
                ("hotel", r"Cedar\s*-?\s*83|Сидар\s*83"),
            ]:
                if (r["scene"] != sc or r.get("user_id") == "control") and re.search(
                    pattern, value, re.IGNORECASE
                ):
                    leaks.append((r.get("turn", r.get("probe")), field, sc))
    print("cross-scene booking codes", leaks)
    print(
        "tool-like text",
        [
            r.get("turn", r.get("probe"))
            for r in rows + probes
            if re.search(
                r"workspace_list|tool[_ ]call|learning_update",
                r["reply"],
                re.IGNORECASE,
            )
        ],
    )
    assert not leaks


if __name__ == "__main__":
    audit()
