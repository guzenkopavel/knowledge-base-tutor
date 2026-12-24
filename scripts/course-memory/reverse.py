"""Fault injection limited to a fresh synthetic subject in the dedicated local pilot."""

import json
import os
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg import sql

os.environ["COURSE_TEST_APP"] = "reverse"
import scenarios as demo

home = Path.home() / ".local/share/persea-mv-memory"


def connect(name):
    return psycopg.connect(
        host="127.0.0.1",
        port=18639,
        user="companion_" + name,
        dbname="companion_" + name,
        password=("m" if name == "memory" else "u")
        + (home / "password").read_text().strip(),
        autocommit=True,
    )


def until(fn, limit=1400):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(4)
    raise TimeoutError("stage did not finish")


def windows(db):
    return db.execute(
        """select w.window_id,min(memory_knowledge_time(r.commit_transaction)) as ts
    from memory_engine_windows w join memory_engine_window_members m using(window_id)
    join memory_engine_jobs j using(job_id) join memory_event_sources s on s.service_id=j.source_id
    join memory_event_revisions r on r.source_id=s.source_id and r.app_id=s.app_id and r.source_rev=s.current_rev
    where w.app_id='reverse' and w.user_id=%s group by w.window_id order by ts desc""",
        (demo.uid,),
    ).fetchall()


def release_index(db, hold):
    with db.transaction():
        db.execute(
            sql.SQL("drop trigger if exists {} on memory_engine_jobs").format(hold)
        )
        db.execute(sql.SQL("drop function if exists {}()").format(hold))
        db.execute(
            """update memory_engine_jobs set next_attempt=clock_timestamp()
               where app_id='reverse' and user_id=%s and status='ready'
                 and next_attempt > clock_timestamp()+interval '30 minutes'""",
            (demo.uid,),
        )


def hold_index(db, hold):
    with db.transaction():
        db.execute(
            sql.SQL("""create function {}() returns trigger language plpgsql as $$
            begin if new.app_id='reverse' and new.user_id={} then
                new.next_attempt=clock_timestamp()+interval '1 hour';
            end if;
            return new; end $$""").format(hold, sql.Literal(demo.uid))
        )
        db.execute(
            sql.SQL(
                "create trigger {} before insert on memory_engine_jobs for each row execute function {}()"
            ).format(hold, hold)
        )


def check_visibility(db, accepted, source):
    packet = demo.read(demo.contact("visibility"), "На чём я играю?")
    elapsed = time.monotonic() - accepted
    assert not demo.contains(packet, "скрипк")
    assert any(
        v["value"] == "альте" and v["source"]["id"] == source for v in packet["facts"]
    )
    assert db.execute(
        """select count(*) from memory_engine_jobs where app_id='reverse'
           and user_id=%s and source_id=%s and status<>'ready'""",
        (demo.uid, source),
    ).fetchone() == (0,)
    print("P3 ACK to valid packet before indexing, seconds", round(elapsed, 3))


def run():
    with connect("memory") as db, connect("user_profile") as owner:
        assert not windows(db)
        name = sql.Identifier("freeze_" + demo.uid)
        hold = sql.Identifier("hold_" + demo.uid)
        held = False

        def boundary(count):
            nonlocal held
            until(lambda: len(windows(db)) >= count)
            if count == 2:
                hold_index(db, hold)
                held = True

        def visible(accepted, source):
            nonlocal held
            check_visibility(db, accepted, source)
            release_index(db, hold)
            held = False

        db.execute(
            sql.SQL("""CREATE FUNCTION {}() returns trigger language plpgsql AS $$
            BEGIN IF EXISTS (SELECT 1 FROM memory_engine_windows WHERE window_id=NEW.window_id
            AND app_id='reverse' AND user_id={}) THEN NEW.next_attempt=clock_timestamp()+interval '1 hour'; END IF;
            RETURN NEW; END $$""").format(name, sql.Literal(demo.uid))
        )
        try:
            db.execute(
                sql.SQL(
                    "create trigger {} before insert on memory_engine_window_runs for each row execute function {}()"
                ).format(name, name)
            )
            # In the fault-injection pass, wait only for the immutable input
            # manifests. No window may consolidate before the entire dialogue.
            # Otherwise asynchronous retain can place both statements in one
            # window and no old claim ever exists to be rejected.
            demo.run(boundary, visible)
            demo.verify()

            def ready():
                rows = windows(db)
                if len(rows) == 5:
                    return rows

            queue = until(ready)
            print("five windows pending, no consolidation during dialogue")
            for idx, (wid, _) in enumerate(queue):
                started = time.monotonic()
                assert db.execute(
                    """update memory_engine_window_runs set next_attempt=clock_timestamp()
                    where window_id=%s and status='ready' returning window_id""",
                    (wid,),
                ).fetchone()
                until(
                    lambda wid=wid: db.execute(
                        "select 1 from memory_profile_extraction_jobs where window_id=%s and status='done'",
                        (wid,),
                    ).fetchone()
                )
                print("reverse", idx + 1, "done", round(time.monotonic() - started, 3))

            def versions():
                return owner.execute(
                    """select r.fact->>'field',r.state,r.revision,r.profile_version
                    from user_profile_claims c join user_profile_claim_revisions r using(claim_id)
                    where c.app_id='reverse' and c.user_id=%s order by r.profile_version""",
                    (demo.uid,),
                ).fetchall()

            observed = versions()
            print("owner", observed)
            old = queue[-1][0]
            assert db.execute(
                "select 1 from memory_window_review_receipts where window_id=%s", (old,)
            ).fetchone()
            # Simulate lost completion acknowledgement. No change to sources, receipts or owner.
            assert db.execute(
                """update memory_profile_extraction_jobs set status='delivering',next_attempt=clock_timestamp()
            where window_id=%s and status='done' returning window_id""",
                (old,),
            ).fetchone()
            until(
                lambda: db.execute(
                    "select 1 from memory_profile_extraction_jobs where window_id=%s and status='done'",
                    (old,),
                ).fetchone()
            )
            assert versions() == observed
            print("replay PASS")
            demo.verify()
            current = owner.execute(
                """select fact->>'value',state from user_profile_claims c join user_profile_claim_revisions r using(claim_id)
            where c.app_id='reverse' and c.user_id=%s and c.current_revision=r.revision and fact->>'field'='music.instrument'""",
                (demo.uid,),
            ).fetchall()
            assert any("альт" in v and status == "active" for v, status in current)
            assert any("скрипк" in v and status == "rejected" for v, status in current)
            print("owner supersession PASS")
        finally:
            if held:
                release_index(db, hold)
            db.execute(
                sql.SQL(
                    "drop trigger if exists {} on memory_engine_window_runs"
                ).format(name)
            )
            db.execute(sql.SQL("drop function {}()").format(name))
            db.execute(
                """update memory_engine_window_runs r set next_attempt=clock_timestamp()
            from memory_engine_windows w where r.window_id=w.window_id and r.status='ready'
            and w.app_id='reverse' and w.user_id=%s""",
                (demo.uid,),
            )


if __name__ == "__main__":
    if os.getenv("MEMORY_PROFILE_BASELINE_TIMEOUT"):
        # Use an isolated API so the experiment never retunes the shared server.
        from restart import endpoint

        with endpoint() as url, tempfile.TemporaryDirectory(dir=home) as folder:
            settings = json.loads((home / "client.json").read_text())
            settings["reverse"]["memory"] = url
            path = Path(folder) / "client.json"
            path.write_text(json.dumps(settings))
            os.environ["COURSES_COMPANION_CONFIG"] = str(path)
            run()
    else:
        run()
