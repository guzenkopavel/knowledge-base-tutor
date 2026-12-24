"""Lose a real owner response and restart the delivery handler in a new process."""

import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from faults import db

from services.memory import window_supersession as handler


class LostAck(Exception):
    pass


def attempt(uid, lose):
    os.environ["MEMORY_PROFILE_ROUTES_FILE"] = str(
        Path.home() / ".local/share/persea-mv-memory/profile.json"
    )
    os.environ["USER_PROFILE_API_URL"] = "http://127.0.0.1:18643"
    with db("memory") as md, md.transaction(force_rollback=True):
        # Recreate only local, unacknowledged delivery state in a rollback-only
        # transaction. Neither the originating key nor its command is rewritten.
        rows = md.execute(
            """SELECT w.window_id FROM memory_engine_windows w
            JOIN memory_window_supersessions s USING(window_id)
            WHERE w.user_id=%s AND w.app_id='reverse' AND s.completed""",
            (uid,),
        ).fetchall()
        assert len(rows) == 1
        wid = rows[0][0]
        snapshot = handler.capture(md, wid)
        lease = uuid4()
        assert md.execute(
            """UPDATE memory_profile_extraction_jobs SET status='delivering',lease_id=%s,
            lease_until=clock_timestamp()+interval '2 minutes'
            WHERE window_id=%s AND status='done' RETURNING window_id""",
            (lease, wid),
        ).fetchone()
        md.execute(
            "UPDATE memory_window_supersessions SET completed=false WHERE window_id=%s",
            (wid,),
        )
        original = handler.submit

        def drop_response(*args):
            receipt = original(*args)
            assert receipt["state"] == "rejected"
            raise LostAck()

        try:
            with patch.object(handler, "submit", drop_response if lose else original):
                handler._deliver_pending(md, snapshot, lease)
        except LostAck:
            assert lose
        else:
            assert not lose
        assert md.execute(
            "SELECT completed FROM memory_window_supersessions WHERE window_id=%s",
            (wid,),
        ).fetchone() == (not lose,)
        print("owner ACK lost" if lose else "owner ACK recovered")


if __name__ == "__main__":
    uid = os.environ["COURSE_TEST_UID"]
    assert re.fullmatch(r"mv[a-f0-9]{15}", uid)
    if len(sys.argv) == 2:
        attempt(uid, sys.argv[1] == "drop")
    else:
        with db("user_profile") as owner:

            def revisions():
                return owner.execute(
                    """SELECT claim_id,revision,state,profile_version FROM user_profile_claims
                       JOIN user_profile_claim_revisions USING(claim_id)
                       WHERE app_id='reverse' AND user_id=%s ORDER BY profile_version""",
                    (uid,),
                ).fetchall()

            before = revisions()
            assert any(row[2] == "rejected" for row in before)
            for stage in ("drop", "recover"):
                subprocess.run([sys.executable, __file__, stage], check=True)
                assert revisions() == before
            print("restart PASS", len(before), "unchanged owner revisions")
