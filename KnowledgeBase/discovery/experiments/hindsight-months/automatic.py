"""Add one dated club rename after the manual checkpoints. Measure native automatic refresh."""
import argparse
import json
import os
import time
from pathlib import Path

from probe import model, observations, request, retain, write

ITEM = {"document_id": "2026-11-30", "timestamp": "2026-11-30T12:00:00Z",
        "context": "Диалог Лины и Миры, 30 ноября.",
        "content": "Лина: Вчера участники переименовали наш книжный клуб. С 29 ноября он называется «Бумажный меридиан».\nМира: А как подписывать летние записи?\nЛина: Там оставь прежнее название «Медный фонарь», так было летом.\nМира: Поняла."}


def main(history, output):
    state = json.loads(history.read_text())
    if "dream_no_changes" not in state["stages"] or output.exists():
        raise ValueError("Expected a completed manual run and a new output file")
    bank = os.environ["HINDSIGHT_BANKS_URL"].rstrip("/") + "/" + state["bank_id"]
    request(bank, "PATCH", "/mental-models/portrait", {"trigger": {"refresh_after_consolidation": True}})
    conf = request(bank, "PATCH", "/config", {"updates": {"enable_auto_consolidation": True}})
    data = {"auto_consolidation": conf.get("config", conf).get("enable_auto_consolidation"),
            "before": model(bank), "item": ITEM}
    data["retain_start"] = time.time()
    data["receipt"] = retain(bank, [ITEM])
    data["retain_return"] = time.time()
    data["immediate"] = model(bank)
    until = time.monotonic() + 180
    observed = False
    while time.monotonic() < until:
        now = time.time()
        if not observed and any("меридиан" in row["text"].lower() for row in observations(bank)):
            data["first_seen_observation"] = now
            observed = True
        v = model(bank)
        if v["last_refreshed_at"] != data["before"]["last_refreshed_at"] and not v["is_stale"]:
            data["first_seen_refresh"] = time.time()
            break
        time.sleep(.5)
    data["after"] = model(bank)
    ops = request(bank, "GET", "/operations?limit=15")
    data["operations"] = [{k: v.get(k) for k in ("id","task_type","status","created_at","completed_at")}
                          for v in ops["operations"]]
    write(output, data)
    print("automatically refreshed:", "first_seen_refresh" in data, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    main(args.history, args.output)
