"""Run in a dedicated live pilot. Compare the course view across two real windows."""

import os
import time

from faults import db
from scenarios import contact, post, read, uid

INSTRUMENT = "music.instrument"
LANGUAGE = "learning.language"


def expect(client, instruments, language=None, conflict=False):
    packet = read(client, "На чём я играю? Как мне объяснять?")
    expected = [(INSTRUMENT, value) for value in instruments]
    if language:
        expected.append((LANGUAGE, language))
    actual = [(f["field"], f["value"]) for f in packet["facts"]]
    assert sorted(actual) == sorted(expected), "Unexpected set of personal facts"
    assert packet["disputed"] == ([INSTRUMENT] if conflict else [])


def wait_for_window(count):
    deadline = time.monotonic() + 900
    with db("memory") as conn:
        while time.monotonic() < deadline:
            rows = conn.execute(
                """SELECT r.status, x.status FROM memory_engine_windows w
                   JOIN memory_engine_window_runs r USING(window_id)
                   LEFT JOIN memory_profile_extraction_jobs x USING(window_id)
                   WHERE w.app_id='a' AND w.user_id=%s""",
                (uid,),
            ).fetchall()
            if rows == [("summarized", "done")] * count:
                return
            time.sleep(4)
    raise TimeoutError("Window or profile has not completed")


def run():
    if os.getenv("COURSE_TEST_UID") or os.getenv("COURSE_TEST_APP", "a") != "a":
        raise ValueError("Requires a fresh synthetic user of the default pilot")
    c = contact("music")
    post(c, "1", "Я играю на скрипке.")
    post(c, "2", "Теперь я также играю на гитаре.")
    expect(c, {"скрипке", "гитаре"})
    post(c, "3", "Я также играю на флейте. Теперь объясняй на русском.")
    before = {"скрипке", "гитаре", "флейте"}
    expect(c, before, "русском")
    post(c, "4", "Как применить это в путешествии?")
    wait_for_window(1)
    expect(c, before, "русском")
    c = contact("music-again")
    expect(c, before, "русском")
    print("additions across window PASS")
    post(c, "5", "Я оговорился, играю на альте, а не на скрипке.")
    expect(c, {"альте", "гитаре", "флейте"}, "русском")
    post(c, "6", "Я больше не играю на флейте.")
    after = {"альте", "гитаре"}
    expect(c, after, "русском")
    post(c, "7", "Как это сказать в кафе?")
    post(c, "8", "А в гостинице?")
    wait_for_window(2)
    expect(c, after, "русском")
    c = contact("music-final")
    expect(c, after, "русском")
    post(c, "9", "Я играю на трубе.")
    expect(c, set(), "русском", conflict=True)
    print("named correction, withdrawal and conflict PASS")


if __name__ == "__main__":
    run()
