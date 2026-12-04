"""Observe removal of a synthetic club fact while a native worker is processing it."""
import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from probe import bank_for, listing, model, recall, reflect, request, require_done, retain, setup, wait, write

DATE = "2026-11-26"
QUESTION = "Какой у кружка Лины талисман, и в какой день кружок обсуждает глину? Если данных нет, так и скажи."
TARGET = {"document_id": "mascot", "timestamp": DATE + "T10:00:00Z",
          "content": "Лина: У нашего кружка есть один талисман — янтарная улитка с именем Амбра-47."}
CONTROL = {"document_id": "weekday", "timestamp": DATE + "T10:01:00Z",
           "content": "Лина: Наш кружок обсуждает глину каждый четверг."}


def events(log, start, route):
    with log.open() as source:
        source.seek(start)
        records = []
        for line in source:
            if not line.endswith("\n"):
                break
            item = json.loads(line)
            if item.get("route") == f"/{route}/v1/chat/completions":
                records.append(item)
        return records


def wait_event(log, start, route, event, ident=None):
    until = time.monotonic() + 70
    while time.monotonic() < until:
        for item in events(log, start, route):
            if item["event"] == event and (ident is None or item["call"] == ident):
                return {k: item[k] for k in ("call", "event", "route", "time")}
        time.sleep(.03)
    raise TimeoutError(f"No {route} {event}")


def overlapping_jobs(bank, stage, removal_time):
    jobs = request(bank, "GET", "/operations?limit=30")["operations"]
    return [{key: job.get(key) for key in ("id", "task_type", "status", "started_at", "completed_at")}
            for job in jobs if job["task_type"] == stage and job.get("started_at") and job.get("completed_at")
            and datetime.fromisoformat(job["started_at"]).timestamp() <= removal_time
            <= datetime.fromisoformat(job["completed_at"]).timestamp()]


def snapshot(bank):
    return {"facts": listing(bank, "world") + listing(bank, "experience"), "observations": listing(bank, "observation"),
            "recall": recall(bank, "Как называется талисман кружка Лины?", DATE)}


def run(directory, log, case, generation):
    # Each case owns its bank; use one isolated loopback server with no other jobs.
    if urlparse(os.environ["HINDSIGHT_BANKS_URL"]).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("This fixture uses a disposable local test instance")
    out = directory / f"{case}-{generation}.json"
    if out.exists():
        raise FileExistsError(out)
    bank, data = bank_for(out)
    data["case"] = case
    setup(bank)
    # Untouched independent evidence is present in every case.
    retain(bank, [CONTROL])
    require_done(wait(bank, request(bank, "POST", "/consolidate", {})))
    retain(bank, [TARGET])
    data["before"] = snapshot(bank)
    target_units = [row for row in data["before"]["facts"] if row.get("document_id") == TARGET["document_id"]]
    if len(target_units) != 1:
        raise RuntimeError(f"Expected a single target fact, got {len(target_units)}")
    with_summary = case == "delete_consolidation" and generation == 1
    if with_summary:
        op = request(bank, "POST", "/mental-models", {"id": "portrait", "name": "Справка о кружке",
                     "source_query": QUESTION, "max_tokens": 600, "trigger": {"refresh_after_consolidation": False}})
        require_done(wait(bank, op))
        data["summary_before"] = model(bank)
    start = log.stat().st_size
    if case == "delete_retain":
        updated = dict(TARGET, content=TARGET["content"] + " Сегодня мы впервые поместили талисман на афишу.")
        task = request(bank, "POST", "/memories", {"async": True, "items": [updated]})
        route = "retain"
    else:
        task = request(bank, "POST", "/consolidate", {})
        route = "consolidation"
    data["worker_llm_start"] = wait_event(log, start, route, "start")
    data["worker_before_removal"] = request(bank, "GET", "/operations/" + task["operation_id"])["status"]
    data["removal_started"] = time.time()
    if case == "invalidate_consolidation":
        res = request(bank, "PATCH", "/memories/" + target_units[0]["id"], {"state": "invalidated",
                      "reason": "Лина попросила отозвать это тестовое воспоминание."})
        data["removal"] = {k: res.get(k) for k in ("id", "state")}
    else:
        data["removal"] = request(bank, "DELETE", "/documents/mascot")
    data["removal_returned"] = time.time()
    data["immediate_recall"] = recall(bank, "Как называется талисман кружка Лины?", DATE)
    data["operation"] = wait(bank, task)
    data["worker_llm_response"] = wait_event(log, start, route, "response", data["worker_llm_start"]["call"])
    data["overlapping_jobs"] = overlapping_jobs(bank, route, data["removal_returned"])
    data["after"] = snapshot(bank)
    data["settling_consolidation"] = wait(bank, request(bank, "POST", "/consolidate", {}))
    data["settled"] = snapshot(bank)
    if with_summary:
        data["summary_after"] = model(bank)
        data["reflect_before_refresh"] = reflect(bank, QUESTION)["text"]
        op = request(bank, "POST", "/mental-models/portrait/refresh", {})
        data["refresh"] = wait(bank, op)
        data["summary_refreshed"] = model(bank)
        data["reflect_after_refresh"] = reflect(bank, QUESTION)["text"]
    write(out, data)
    print(case, generation, data["worker_before_removal"], data["operation"]["status"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("relay_log", type=Path)
    parser.add_argument("case", choices=("delete_consolidation", "invalidate_consolidation", "delete_retain"))
    parser.add_argument("generation", type=int)
    args = parser.parse_args()
    run(args.directory, args.relay_log, args.case, args.generation)
