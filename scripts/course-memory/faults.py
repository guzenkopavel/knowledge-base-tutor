"""Exercise optional automation and revocation against the dedicated live pilot."""

import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from services.courses.companion_client import Companion, CompanionError


def db(service):
    password = (
        (Path.home() / ".local/share/persea-mv-memory/password").read_text().strip()
    )
    return psycopg.connect(
        host="127.0.0.1",
        port=18639,
        user="companion_" + service,
        dbname="companion_" + service,
        password=("m" if service == "memory" else "u") + password,
        autocommit=True,
    )


def wait_state(conn, uid, states):
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        row = conn.execute(
            """select r.status from memory_engine_windows w join memory_engine_window_runs r using(window_id) where w.user_id=%s and r.status=any(%s)""",
            (uid, states),
        ).fetchone()
        if row:
            return row[0]
        time.sleep(1)
    raise TimeoutError("worker not ready")


def submit(app):
    uid = "fault" + uuid.uuid4().hex[:15]
    c = Companion(app, "demo", uid)
    for i, t in enumerate(
        (
            "Я играю на фортепиано.",
            "Начнём с кафе.",
            "Можно подсказку?",
            "Теперь хочу проверить ответ.",
        )
    ):
        k = "s" + str(i)
        at = datetime.now(UTC).isoformat()
        ack = c.write(k, k, "user", t, at)
        if not i:
            assert c.write(k, k, "user", t, at)["source"] == ack["source"]
    return c, uid


def main():
    with db("memory") as md, db("user_profile") as pd:
        manual, u = submit("manual")
        assert manual.context("Инструмент?")["coverage"]["semantic"] == "disabled"
        c, uid = submit("b")
        p = c.context("Инструмент?")
        assert p["facts"] and c.valid(p["packet_id"])
        print(
            "live revoke",
            wait_state(
                md,
                uid,
                [
                    "submitting",
                    "polling",
                    "retained",
                    "consolidation_polling",
                    "summary_polling",
                ],
            ),
        )
        c.revoke("s0")
        assert not c.valid(p["packet_id"])
        c.revoke("s0")
        try:
            c.write(
                "s0",
                "s0",
                "user",
                "Я играю на фортепиано.",
                datetime.now(UTC).isoformat(),
            )
        except CompanionError as err:
            assert err.status in (409, 403)
        else:
            raise AssertionError("revoked replay accepted")
        assert not Companion("b", "demo", uid, session="fresh").context("Инструмент?")[
            "facts"
        ]
        print("revoke and packet invalidation PASS")
        wait_state(md, u, ["summarized"])
        assert md.execute(
            """select count(*) from memory_profile_extraction_jobs x join memory_engine_windows w using(window_id) where w.user_id=%s""",
            (u,),
        ).fetchone() == (0,)
        assert pd.execute(
            "select count(*) from user_profile_claims where user_id=any(%s)",
            ([u, uid],),
        ).fetchone() == (0,)
        print("disabled automation PASS")


if __name__ == "__main__":
    main()
