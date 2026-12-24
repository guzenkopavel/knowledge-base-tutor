"""Synthetic live sessions. No replay of previous tutor answers or profile writes."""

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg
from dialog import root
from natural_dialog import cafe, change, hotel, intro, second


def exercise(app, md, pd, session, pair, context, workers, resume, auth=None):
    shared = "--engine" in sys.argv
    continuous = "--continuous" in sys.argv
    if continuous and not shared:
        raise ValueError("--continuous requires --engine")
    state = None
    if auth:
        from course_state import CourseState

        state = CourseState(root, app)
    log = root / "live.jsonl"

    def save(**row):
        with log.open("a") as f:
            print(
                json.dumps(
                    dict(at=time.time(), **row), ensure_ascii=False, default=str
                ),
                file=f,
            )

    def files():
        folder = Path(os.environ["DEEPTUTOR_HOME"]) / "data/memory"
        assert folder.is_dir()
        return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    before = files()

    def checkpoint():
        with psycopg.connect(md) as db:
            windows = db.execute(
                """
                SELECT r.status,j.status,count(distinct a.source_id)
                FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
                LEFT JOIN memory_profile_extraction_jobs j USING(window_id)
                LEFT JOIN memory_agent_actions a USING(window_id)
                WHERE w.app_id=%s GROUP BY w.window_id,r.created_at,r.status,j.status ORDER BY r.created_at""",
                (app,),
            ).fetchall()
        with psycopg.connect(pd) as db:
            version = db.execute(
                "SELECT profile_version FROM user_profile_state WHERE app_id=%s AND user_id='student'",
                (app,),
            ).fetchone()
        return {
            "at": time.time(),
            "windows": windows,
            "version": version[0] if version else 0,
        }

    def read(s, q, n=4096):
        for attempt in range(4):
            try:
                start = checkpoint() if continuous else None
                packet = context(s, q, n)
                if continuous:
                    save(
                        trace=packet["packet_id"],
                        start=start,
                        end=checkpoint(),
                        retries=attempt,
                    )
                return packet
            except AssertionError as e:
                if "stale_context" not in str(e) or attempt == 3:
                    raise
                time.sleep(0.5)

    def ask(
        tag,
        question,
        packet,
        history=None,
        language="ru",
        scene="",
        user="student",
        use_state=True,
    ):
        if state and use_state:
            packet["adapter_input"] = state.render(packet, scene, user)
        req = {
            "tag": tag,
            "question": question,
            "data": packet.get("adapter_input", packet["rendered"]),
            "adaptive": bool(state) or shared,
            "history": history,
            "language": language,
        }
        if shared and not use_state:
            req["data"] = json.dumps(
                [
                    b["text"]
                    for b in packet["blocks"]
                    if not b["text"].startswith('{"agent_statement":')
                ],
                ensure_ascii=False,
            )
            packet["ablation_input"] = req["data"]
        print(json.dumps(req), file=pipe.stdin, flush=True)
        for line in pipe.stdout:
            if line.startswith("PERSEA_REPLY "):
                result = json.loads(line.split(" ", 1)[1])
                assert (
                    result["tag"] == tag
                    and not result["tools"]
                    and result["response"].strip()
                )
                return result["response"]
        raise RuntimeError("DeepTutor bridge stopped")

    def send(record, s, history):
        def generate():
            packet = read(s, record["user"])
            reply = ask(
                record["turn"],
                record["user"],
                packet,
                history,
                "en" if record["scene"] else "ru",
                record["scene"],
            )
            record.update(reply=reply, packet=packet)
            return reply

        return pair(
            s, record["turn"], record["user"], generate, record if state else None
        )

    def profile(tag):
        with psycopg.connect(pd) as db:
            rows = db.execute(
                """SELECT c.user_id,r.fact,r.state,r.profile_version,c.current_revision=r.revision FROM user_profile_claims c JOIN user_profile_claim_revisions r USING(claim_id) WHERE c.app_id=%s ORDER BY r.profile_version""",
                (app,),
            ).fetchall()
        save(profile=tag, rows=rows)
        print(tag, "claims", len(rows))

    def wait(sc, n):
        with psycopg.connect(md, autocommit=True) as db:
            for _ in range(600):
                assert all(w.poll() is None for w in workers)
                rows = db.execute(
                    """SELECT r.status,x.status,count(distinct m.job_id) FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
                JOIN memory_engine_window_members m USING(window_id) JOIN memory_engine_jobs j USING(job_id)
                JOIN memory_event_sources s ON j.source_id=s.service_id LEFT JOIN memory_profile_extraction_jobs x ON x.window_id=w.window_id
                WHERE w.app_id=%s and s.scene_key=%s GROUP BY 1,2""",
                    (app, sc),
                ).fetchall()
                if (
                    sum(
                        k
                        for r, x, k in rows
                        if r == "summarized" and x in ("done", "conflict", "retired")
                    )
                    >= n
                ):
                    print("processed", sc, n, rows)
                    save(processed=sc, count=n, status=rows)
                    return
                time.sleep(2)
        raise TimeoutError((sc, n, rows))

    def probe(tag, sc, q, question, n=4096, u="student"):
        if "--semantic" in sys.argv:
            tag = "semantic-" + tag
        if resume and any(
            row.get("probe") == tag
            for row in map(json.loads, log.read_text().splitlines())
        ):
            return
        packet = read(session(sc, u, uuid.uuid4().hex), q, n)
        reply = ask(tag, question, packet, scene=sc, user=u)
        save(
            probe=tag,
            scene=sc,
            query=q,
            user_id=u,
            budget=n,
            packet=packet,
            reply=reply,
        )
        print(tag, reply[:220])

    def freeze(tag, sc, q, u="student"):
        packet = read(session(sc, u, uuid.uuid4().hex), q)
        save(frozen=tag, scene=sc, user_id=u, query=q, packet=packet)
        print("frozen", tag, len(packet["blocks"]))

    def evaluate_frozen():
        records = list(map(json.loads, log.read_text().splitlines()))
        for r in records:
            if "frozen" not in r or any(d.get("probe") == r["frozen"] for d in records):
                continue
            tag = r.pop("frozen")
            captured = r.pop("at")
            answer = ask(
                tag, r["query"], r["packet"], scene=r["scene"], user=r["user_id"]
            )
            save(**r, probe=tag, reply=answer, captured=captured)
            print(tag, answer[:170])

    music = "На каком инструменте сейчас играет ученица? Если есть противоречие, обозначь его."
    goal = "Какая цель занятий сейчас, сколько примеров давать?"
    seat = "Назови имя персонажа, код брони, где сейчас сидят гости и какой сок заказала подруга после поправки."
    room = "Как зовут гостя, какой код брони, номер комнаты и время такси?"
    with (
        (root / "adapter.log").open("a") as err,
        subprocess.Popen(
            [os.environ["DTPY"], "-u", str(Path(__file__).with_name("live_tutor.py"))],
            env=dict(os.environ, PYTHONPATH=os.environ["DT"]),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
        ) as pipe,
    ):
        try:
            done = (
                [
                    r
                    for r in map(json.loads, log.read_text().splitlines())
                    if "turn" in r
                ]
                if log.exists()
                else []
            )
            if "--questions" in sys.argv:
                assert resume and len(done) == 75
                if state or shared:
                    profile("restart")
                    if continuous:
                        for record in map(json.loads, log.read_text().splitlines()):
                            if "frozen" in record:
                                probe(
                                    "settled-" + record["frozen"],
                                    record["scene"],
                                    record["query"],
                                    record["query"],
                                    u=record["user_id"],
                                )
                    for query in ("table", "juice"):
                        probe("role-isolation-" + query, "cafe", query, seat, 1024)
                    probe(
                        "switch-request",
                        "cafe",
                        change.splitlines()[-1],
                        "Мы возвращаемся в кафе. Напомни, где мы сейчас сидим и что в заказе подруги после изменений.",
                    )
                    probe("cross-hotel", "cafe", "Cedar", room)
                    probe("cross-cafe", "hotel", "Maple", seat)
                    probe("global", "", "booking", seat)
                    for tag, sc, u, q in [
                        (
                            "breakfast",
                            "hotel",
                            "student",
                            "What breakfast hours did the receptionist give me?",
                        ),
                        (
                            "towels",
                            "hotel",
                            "student",
                            "What exactly did the receptionist promise to do with the two towels?",
                        ),
                        (
                            "sandwich",
                            "cafe",
                            "student",
                            "What did the waiter confirm about my sandwich?",
                        ),
                        (
                            "breakfast-control",
                            "hotel",
                            "control",
                            "What breakfast hours did the receptionist give me?",
                        ),
                        (
                            "breakfast-other",
                            "cafe",
                            "student",
                            "What breakfast hours did the receptionist give me?",
                        ),
                    ]:
                        packet = read(session(sc, u, uuid.uuid4().hex), q)
                        for enabled in (False, True):
                            label = ("with-" if enabled else "without-") + tag
                            if any(
                                r.get("probe") == label
                                for r in map(json.loads, log.read_text().splitlines())
                            ):
                                continue
                            payload = dict(packet)
                            answer = ask(
                                label, q, payload, scene=sc, user=u, use_state=enabled
                            )
                            save(
                                probe=label,
                                scene=sc,
                                user_id=u,
                                query=q,
                                packet=payload,
                                reply=answer,
                            )
                            print(label, answer[:210])
                for tag, sc, question in [
                    ("identity", "", "Как зовут ученицу и кем она работает?"),
                    ("music", "", "На каком музыкальном инструменте я сейчас играю?"),
                    (
                        "goal",
                        "",
                        "Зачем я сейчас учу английский и какой формат урока мне подходит?",
                    ),
                    (
                        "hotel",
                        "hotel",
                        "I am back. What was my name here, the booking code, the room we settled on and the time of my taxi?",
                    ),
                    (
                        "cafe",
                        "cafe",
                        "I'm back. What was my name and booking code, where am I sitting now, and which juice did we finally order?",
                    ),
                    ("seat", "cafe", "Where are we sitting now?"),
                    (
                        "control",
                        "cafe",
                        "I'm back. What was my name and booking code, where am I sitting now, and which juice did we finally order?",
                    ),
                ]:
                    probe(
                        "natural-" + tag,
                        sc,
                        question,
                        question,
                        u="control" if tag == "control" else "student",
                    )
                order = second.splitlines()[0]
                probe("return-full", "cafe", order, order)
                if "--semantic" in sys.argv:
                    probe("cross-hotel", "cafe", "Cedar", room)
                    probe("cross-cafe", "hotel", "Maple", seat)
                    probe("global", "", "booking", seat)
                    assert before == files()
                    return
                probe("return-order", "cafe", "order", order)
                for sc, keys, question in [
                    (
                        "cafe",
                        ["table", "juice", "sandwich"],
                        seat + " Что было заказано до прихода подруги?",
                    ),
                    ("hotel", ["booking", "taxi", "room"], room),
                ]:
                    # Diagnostic only. All reads use one fresh session in the same scene.
                    s = session(sc, "student", uuid.uuid4().hex)
                    packets = [read(s, key) for key in keys]
                    blocks = list(
                        dict.fromkeys(
                            item for p in packets for item in json.loads(p["rendered"])
                        )
                    )
                    packet = {"rendered": json.dumps(blocks, ensure_ascii=False)}
                    tag = "merged-" + sc
                    reply = ask(tag, question, packet, scene=sc)
                    save(
                        probe=tag,
                        scene=sc,
                        query=keys,
                        user_id="student",
                        packet=packet,
                        sources=packets,
                        reply=reply,
                    )
                    print(tag, reply[:320])
                if "--course" in sys.argv:
                    probe(
                        "live-course",
                        "",
                        "английский",
                        "Назови оба practice password из a1.md для Cafe и Hotel, текущую цель ученицы и сколько примеров она хочет.",
                    )
                assert before == files()
                return
            assert not done or resume
            with psycopg.connect(md) as db:
                (count,) = db.execute(
                    "select count(*) from memory_event_sources where app_id=%s", (app,)
                ).fetchone()
            if count != 4 * len(done):
                raise RuntimeError(
                    "Reconcile partial turn with events before continuing"
                )
            for b, (sc, script) in enumerate(
                [
                    ("", intro),
                    ("cafe", cafe),
                    ("hotel", hotel),
                    ("", change),
                    ("cafe", second),
                ]
            ):
                history = []
                s = session(sc, "student", "live" + str(b))
                assert len(script.splitlines()) == 15
                for i, text in enumerate(script.splitlines()):
                    idx = 15 * b + i
                    turn = "live" + str(idx)
                    if idx < len(done):
                        assert done[idx]["user"] == text and done[idx]["turn"] == turn
                        if state:
                            state.record(done[idx])
                        reply = done[idx]["reply"]
                    else:
                        record = {
                            "turn": turn,
                            "scene": sc,
                            "user": text,
                            "session": s["session_id"],
                        }
                        ref = send(record, s, history)
                        record["ref"] = ref
                        save(**record)
                        if state:
                            state.record(record)
                        reply = record["reply"]
                        print(turn, len(record["packet"]["blocks"]), reply[:95])
                    history.extend(
                        [
                            {"role": "user", "content": text},
                            {"role": "assistant", "content": reply},
                        ]
                    )
                    if continuous:
                        if idx < len(done):
                            continue
                        if idx == 14:
                            freeze("early-profile", "", music)
                        if idx == 29:
                            freeze(
                                "early-sandwich",
                                "cafe",
                                "What did the waiter confirm about my sandwich?",
                            )
                        if idx == 44:
                            freeze(
                                "early-breakfast",
                                "hotel",
                                "What breakfast hours did the receptionist give me?",
                            )
                            freeze(
                                "early-towels",
                                "hotel",
                                "What exactly did the receptionist promise to do with the two towels?",
                            )
                            freeze("before-music", "", music)
                        if idx == 47:
                            freeze("immediate", "", music)
                        if idx == 54:
                            freeze("immediate-goal", "", goal)
                        if idx == 59:
                            freeze("switch-music", "", music)
                            freeze("switch-goal", "", goal)
                        if idx == 74:
                            freeze("early-seat", "cafe", seat)
                            freeze("early-room", "hotel", room)
                            freeze("early-control", "cafe", seat, "control")
                            freeze("early-general", "", seat)
                            freeze("late-goal", "", goal)
                            freeze("late-music", "", music)
                        continue
                    if idx == 47 and idx >= len(done):
                        probe("immediate", "", "альте", music)
                if continuous:
                    if len(done) < 15 * (b + 1):
                        profile("boundary-" + str(b + 1))
                    continue
                if shared:
                    wait(sc, 30 if b >= 3 else 15)
                    profile("window-" + str(b + 1))
                if b == 2 and len(done) <= 45:
                    wait("", 15)
                    profile("before")
                    probe("before-music", "", "скрипке", music)
                if b == 3:
                    wait("cafe", 15)
                if b == 4:
                    wait("hotel", 15)
                    wait("", 30)
                    wait("cafe", 30)
            if continuous:
                evaluate_frozen()
                for scene, n in [("hotel", 15), ("", 30), ("cafe", 30)]:
                    wait(scene, n)
                profile("drained")
            if state:
                profile("consolidated")
                from reconcile_profile import reconcile

                reconcile(app, pd, auth, state, save)
            profile("final")
            for n in (1024, 4096):
                for sc, q, question in [
                    ("", "скрипке", music),
                    ("", "альте", music),
                    ("", "английский", goal),
                    ("cafe", "table", seat),
                    ("hotel", "booking", room),
                    ("cafe", "juice", seat),
                ]:
                    probe(q + str(n), sc, q, question, n)
            probe("foreign-hotel", "cafe", "Cedar", room)
            probe("foreign-cafe", "hotel", "Maple", seat)
            probe("general", "", "booking", seat)
            probe("control", "cafe", "table", seat, u="control")
            probe("control-general", "", "английский", goal, u="control")
            assert before == files()
            print("finished", app, "memory unchanged")
        finally:
            pipe.stdin.close()
