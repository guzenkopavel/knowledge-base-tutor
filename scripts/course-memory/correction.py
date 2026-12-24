"""Live, single-source self-correction, no previous personal assertion."""

import uuid
from datetime import UTC, datetime

from services.courses.companion_client import Companion

if __name__ == "__main__":
    for correction in [
        "Я оговорился, играю на альте, а не на скрипке.",
        "Я ошиблась, я играю на альте, а не на скрипке.",
        "I misspoke, I play the viola, not the violin.",
    ]:
        uid = "once" + uuid.uuid4().hex[:15]
        c = Companion("manual", "demo", uid)
        c.write("one", "one", "user", correction, datetime.now(UTC).isoformat())
        fresh = Companion("manual", "demo", uid, session="fresh")
        packet = fresh.context("На чём я играю?", 1024)
        assert fresh.valid(packet["packet_id"])
        assert not any(s in str(packet) for s in ("скрипк", "violin"))
        assert len(packet["facts"]) == 1
        item = packet["facts"][0]
        assert item["field"] == "music.instrument"
        assert item["source"]["id"] and item["value"] in ("альте", "viola")
        print("sole correction PASS", uid)
