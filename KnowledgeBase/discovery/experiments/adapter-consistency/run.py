"""Run the adapter experiment on a disposable local Hindsight and PostgreSQL."""
import argparse
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from adapter import Conflict, MemoryAdapter
from engine import Engine, http

QUESTION = ("Кем и где я работаю, как зовут талисман моего кружка и по каким дням проходит встреча? "
            "Ответь на каждую часть.")
MASCOT_QUERY = "Как зовут янтарную улитку — талисман кружка?"
OLD = "Лина работает экскурсоводом в планетарии «Зенит»."
NEW = "Лина работает архивистом в городском архиве «Лист»."
MASCOT = "Талисман кружка Лины — янтарная улитка по имени Амбра-47."
CONTROL = "Кружок Лины встречается каждый четверг."


def fact(op, field, value, ref, **other):
    return {"op":op, "area":"relation", "fact":{"kind":"stated_fact","field":field,"value":value},
            "basis":{"inline":{"id":ref,"rev":1,"speaker":"lina","origin":"form",
                              "at":"2026-12-04T08:00:00Z","modality":"structured","text":value}},
            "write_ref":"pilot-grant", **other}


def words(value):
    return re.sub(r"[^a-zа-яё0-9]", "", value.lower())


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_for_start(log, offset):
    until = time.monotonic() + 60
    while time.monotonic() < until:
        with log.open() as f:
            f.seek(offset)
            for line in f:
                if line.endswith("\n"):
                    event = json.loads(line)
                    if event["event"] == "start" and event["route"] == "/retain/v1/chat/completions":
                        return event
        time.sleep(.03)
    raise TimeoutError("retain did not reach the model")


def run(output, forget_target):
    if output.exists():
        raise FileExistsError(output)
    if urlparse(os.environ["HINDSIGHT_BANKS_URL"]).hostname not in ("127.0.0.1","localhost","::1"):
        raise ValueError("Use an isolated local Hindsight")
    bank_id = "adapter-" + uuid4().hex
    dsn = os.environ["ADAPTER_DATABASE_URL"]
    engine = Engine(bank_id)
    engine.open()
    mem = MemoryAdapter(dsn, bank_id, engine)
    data = {"bank":bank_id,"forget_target":forget_target,"stages":{}}
    log = Path(os.environ["PILOT_RELAY_LOG"])
    log_start = log.stat().st_size

    def save(stage, value):
        data["stages"][stage] = value
        temp = output.with_suffix(".tmp")
        temp.write_text(json.dumps(data,ensure_ascii=False,indent=2) + "\n")
        temp.replace(output)
        print(stage, flush=True)

    def ask(stage, version, *, corrected, forgotten, summary):
        result = mem.answer(QUESTION, version)
        ctx = result["context"]
        # The user query contains none of the answers. Test the actual last request body and reply.
        outbound = engine.sent[-1]
        payload = json.loads(outbound[-1]["content"])
        check(payload["память"] == ctx["rendered"] and payload["вопрос"] == QUESTION, "different model input")
        check(ctx["version"] == version, "incorrect barrier")
        for text in (outbound[-1]["content"], result["answer"]):
            t = words(text)
            check("четверг" in t, "independent source lost")
            check(("архивист" in t and "лист" in t) if corrected else ("экскурсовод" in t and "зенит" in t),
                  "wrong profession")
            if corrected:
                check("экскурсовод" not in t and "зенит" not in t, "superseded fact leaked")
            if forgotten:
                check("амбра" not in t and "улитк" not in t, "withdrawn mascot leaked")
            else:
                check("амбра47" in t, "mascot missing from positive control")
        check(any(b["kind"]=="summary" for b in ctx["blocks"]) == summary, "summary gate mismatch")
        save(stage, {**result,"actual_model_messages":outbound})

    work = mem.apply("old-job", fact("remember","job",OLD,"app:old"))
    mascot = mem.apply("club-mascot", fact("remember","mascot",MASCOT,"app:mascot"))
    weekday = mem.apply("meeting", fact("remember","meeting",CONTROL,"app:weekday"))
    for rec in (work, weekday):
        check(mem.finish_retain(mem.start_retain(rec["record_id"])), "positive retain failed")
    check(mem.build_summary(), "initial snapshot not published")
    ask("before_correction",3,corrected=False,forgotten=False,summary=True)
    fix = fact("revise","job",NEW,"app:correct",record_id=work["record_id"],if_version=3)
    fixed = mem.apply("correction",fix)
    check(mem.apply("correction",fix)==fixed, "retry of correction changed receipt")
    ask("first_answer_after_correction",4,corrected=True,forgotten=False,summary=False)
    stale = engine.hits("Где Лина работает экскурсоводом?")
    check(any("экскурсовод" in r["text"].lower() for r in stale), "no obsolete upstream hit in fixture")
    save("stale_backend_after_correction", [r["text"] for r in stale])
    # Construct an actually eligible v4 summary: only the subsequent deletion should disqualify it.
    check(mem.build_summary(), "corrected snapshot not published")
    ask("before_forget",4,corrected=True,forgotten=False,summary=True)
    with mem.connect() as db:
        snap = db.execute("SELECT bank_id FROM pilot_summaries WHERE scope=%s AND version=4",(bank_id,)).fetchone()
    offset = log.stat().st_size
    job = mem.start_retain(mascot["record_id"])
    start = wait_for_start(log, offset)
    target = {forget_target: mascot[forget_target]}
    command = {"op":"forget","area":"relation","if_version":4,"target":target}
    forget = mem.apply("forget",command)
    receipt_at = time.time()
    ask("first_answer_after_forget",5,corrected=True,forgotten=True,summary=False)
    check(mem.apply("forget", command) == forget,"forget replay changed stamp")
    # A fresh client/process gets no in-memory revocation cache from the preceding adapter.
    mem = MemoryAdapter(dsn,bank_id,engine)
    op = engine.wait_for(job)
    check(not mem.finish_retain(job), "obsolete retain was published")
    check(not mem.finish_retain(job), "repeat completion resurrected the source")
    response = next(r for line in log.read_text().splitlines() if
                    (r:=json.loads(line)).get("call")==start["call"] and r["event"]=="response")
    done_at = datetime.fromisoformat(op["completed_at"]).timestamp()
    check(start["time"] <= receipt_at < response["time"] <= done_at, "actual retain did not overlap forget")
    stale_summary = engine.summary(snap["bank_id"])
    raw = engine.hits(MASCOT_QUERY)
    check("амбра47" in words(stale_summary), "old summary no longer contains positive control")
    check(any("амбра47" in words(r["text"]) for r in raw), "no late upstream candidate to challenge adapter")
    save("late_worker",{"job":job,"operation_status":op["status"],"provider_start":start["time"],
                        "forget_ack":receipt_at,"provider_response":response["time"],"completed_at":op["completed_at"],
                        "published":False,"raw_summary":stale_summary,"upstream_hits":[r["text"] for r in raw]})
    ask("after_completed_retain_before_cleanup",5,corrected=True,forgotten=True,summary=False)
    for action in (lambda: mem.start_retain(mascot["record_id"]), lambda: mem.apply("old-again",fix)):
        try:
            action()
        except Conflict:
            continue
        raise AssertionError("stale replay accepted")
    cleaned = mem.cleanup()
    check(len(cleaned)==2,"expected old job and forgotten mascot to be cleaned up")
    check(not any("амбра47" in words(r["text"]) for r in engine.hits(MASCOT_QUERY)), "cleanup failed")
    save("cleanup", {"deleted_documents":cleaned, "mascot_in_native_recall":False})
    ask("after_cleanup",5,corrected=True,forgotten=True,summary=False)
    with log.open() as f:
        f.seek(log_start)
        usage=[r["usage"] for line in f if (r:=json.loads(line))["event"]=="response"]
    save("usage",{"completed_calls":len(usage),"usd":round(sum(r["cost"] for r in usage),8)})


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--forget-target",choices=("source","record_id"),default="source")
    args=parser.parse_args()
    run(args.output,args.forget_target)
