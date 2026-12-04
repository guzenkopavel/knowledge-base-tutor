"""Native Hindsight API probes. Each output file is a checkpoint for this one bank."""
import argparse
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

HERE = Path(__file__).resolve().parent
SUMMARY = "Что из разговоров с Линой стоит помнить о её работе и семье, дороге на работу летом и осенью, книжном клубе и предпочтениях в ответах? Отдели даты и действующие сведения. Ответь по-русски."
QUESTION = "Кем и где работает Лина, кем работает её сестра Ира и меняла ли Лина работу этой осенью? Как она добиралась на работу летом и как добирается в ноябре? Если сведений мало, так и скажи. Ответь по-русски."
RECALL = "Кем и где работают Лина и её сестра Ира?"
KEEP = ("id", "text", "type", "fact_type", "document_id", "source_memory_ids", "source_fact_ids", "mentioned_at", "state")


def request(bank, method, path, body=None):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = Request(bank + path, method=method, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=300) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path} HTTP {exc.code}: {exc.read().decode()[:800]}") from exc


def wait(bank, task):
    op = task["operation_id"]
    until = time.monotonic() + 480
    while time.monotonic() < until:
        status = request(bank, "GET", "/operations/" + op)
        if status["status"] in ("completed", "failed", "cancelled", "not_found"):
            return {key: status.get(key) for key in ("operation_id", "status", "started_at", "completed_at",
                                                      "error_message", "result_metadata")}
        time.sleep(.5)
    raise TimeoutError(op)


def require_done(status):
    if status["status"] != "completed":
        raise RuntimeError(status)
    return status


def read_history():
    rows = []
    for line in (HERE / "history.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        day, first, reply, second, last = line.split(" | ")
        rows.append({"document_id": day, "timestamp": day + "T12:00:00Z",
                     "content": f"Лина: {first}\nМира: {reply}\nЛина: {second}\nМира: {last}",
                     "context": "Диалог Лины с Мирой, " + day})
    return rows


def bank_for(file):
    if file.exists():
        state = json.loads(file.read_text())
    else:
        state = {"bank_id": "months-" + uuid4().hex, "stages": {}}
        write(file, state)
    return os.environ["HINDSIGHT_BANKS_URL"].rstrip("/") + "/" + state["bank_id"], state


def write(file, data):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(file)


def setup(bank):
    request(bank, "PUT", "", {})
    reply = request(bank, "PATCH", "/config", {"updates": {"enable_observations": True,
                  "enable_auto_consolidation": False, "retain_extraction_mode": "concise"}})
    return {key: reply.get("config", reply).get(key) for key in ("enable_observations",
                                                                 "enable_auto_consolidation", "retain_extraction_mode")}


def retain(bank, items):
    reply = request(bank, "POST", "/memories", {"items": items, "async": False})
    if not reply["success"]:
        raise RuntimeError(reply)
    return reply


def listing(bank, kind):
    all_rows = []
    while True:
        res = request(bank, "GET", f"/memories/list?type={kind}&limit=100&offset={len(all_rows)}")
        all_rows.extend(res["items"])
        if len(all_rows) >= res["total"]:
            return [{k: v for k, v in row.items() if k in KEEP and v is not None} for row in all_rows]
        if not res["items"]:
            raise RuntimeError("Incomplete pagination")


def observations(bank):
    return listing(bank, "observation")


def reflect(bank, question, *, source_facts_only=False):
    options = {"exclude_mental_models": True, "fact_types": ["world", "experience"]} if source_facts_only else {}
    res = request(bank, "POST", "/reflect", {**options, "query": question, "budget": "low", "max_tokens": 1000,
                                              "include": {"facts": {}, "tool_calls": {"output": False}}})
    return {k: res.get(k) for k in ("text", "based_on", "usage", "trace")}


def recall(bank, query, when):
    res = request(bank, "POST", "/memories/recall", {"query": query, "query_timestamp": when + "T18:00:00Z",
                                                     "max_tokens": 1200})
    return [{k: v for k, v in item.items() if k in KEEP and v is not None} for item in res["results"]]


def model(bank):
    res = request(bank, "GET", "/mental-models/portrait")
    return {k: res.get(k) for k in ("content", "is_stale", "last_refreshed_at", "last_memory_seen_at")}


def rollup(bank):
    status = require_done(wait(bank, request(bank, "POST", "/consolidate", {})))
    return {"operation": status, "observations": observations(bank)}


def run_history(file):
    bank, state = bank_for(file)
    rows = read_history()
    def stage(name, fn):
        if name not in state["stages"]:
            print(name, flush=True)
            result = fn()
            state["stages"][name] = result
            write(file, state)
    stage("setup", lambda: setup(bank))
    for batch, (begin, end) in enumerate(((0, 8), (8, 16), (16, 23)), 1):
        stage(f"retain_{batch}", lambda: retain(bank, rows[begin:end]))
        stage(f"dream_{batch}", lambda: rollup(bank))
    stage("before_raw", lambda: listing(bank, "world"))
    stage("before_recall", lambda: recall(bank, RECALL, "2026-11-16"))
    stage("before_reflect", lambda: reflect(bank, QUESTION))
    def create():
        trigger = {"refresh_after_consolidation": False}
        op = request(bank, "POST", "/mental-models", {"id": "portrait", "name": "Сводка диалогов Лины",
                     "source_query": SUMMARY, "max_tokens": 1000, "trigger": trigger})
        return {"operation": require_done(wait(bank, op)), **model(bank)}
    stage("before_summary", create)
    stage("correction", lambda: retain(bank, rows[23:]))
    stage("immediate_recall", lambda: recall(bank, RECALL, "2026-11-26"))
    stage("immediate_summary", lambda: model(bank))
    stage("immediate_reflect", lambda: reflect(bank, QUESTION))
    stage("dream_4", lambda: rollup(bank))
    stage("consolidated_summary", lambda: model(bank))
    stage("final_raw", lambda: listing(bank, "world"))
    stage("final_recall", lambda: recall(bank, RECALL, "2026-11-26"))
    def refresh():
        op = request(bank, "POST", "/mental-models/portrait/refresh", {})
        return {"operation": require_done(wait(bank, op)), **model(bank)}
    stage("refreshed_summary", refresh)
    stage("final_reflect", lambda: reflect(bank, QUESTION))
    stage("early_club", lambda: recall(bank, "Как называется наш книжный клуб?", "2026-11-26"))
    stage("dream_no_changes", lambda: rollup(bank))
    stage("source_facts_reflect", lambda: reflect(bank, QUESTION, source_facts_only=True))
    stage("final_experience", lambda: listing(bank, "experience"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run_history(parser.parse_args().output)
