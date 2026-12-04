"""Follow-up probes on the same disposable scope. Run once after run.py."""
import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError

from adapter import MemoryAdapter
from engine import Engine, http
from run import fact, words, check


def run(first, output):
    if output.exists():
        raise FileExistsError(output)
    saved = json.loads(first.read_text())
    engine = Engine(saved["bank"])
    mem = MemoryAdapter(os.environ["ADAPTER_DATABASE_URL"], saved["bank"], engine)
    data = {}
    def save(name, item):
        data[name] = item
        output.write_text(json.dumps(data,ensure_ascii=False,indent=2) + "\n")
        print(name, flush=True)

    with mem.connect() as db:
        snap = db.execute("SELECT bank_id FROM pilot_summaries WHERE scope=%s AND version=4",
                          (mem.scope,)).fetchone()["bank_id"]
        prior = db.execute("SELECT document_id FROM pilot_sources WHERE scope=%s AND source_id='app:mascot'",
                           (mem.scope,)).fetchone()["document_id"]
        job = db.execute("""SELECT job_id,document_id,text_value FROM pilot_retains JOIN pilot_sources
            USING (scope,document_id) WHERE scope=%s AND source_id='app:weekday'""", (mem.scope,)).fetchone()
        record = db.execute("SELECT record_id FROM pilot_sources WHERE scope=%s AND source_id='app:correct'",
                            (mem.scope,)).fetchone()["record_id"]
    base = engine.root + "/" + snap
    url = base + "/mental-models/summary?detail=full"
    before = http("GET",url)
    result = http("DELETE",base + "/documents/" + prior)
    after = http("GET",url)
    check(result["success"] and "амбра47" in words(before["content"]), "missing fixture")
    save("native_model_on_delete_only", {"before_stale":before["is_stale"], "after_stale":after["is_stale"],
        "same_content":before["content"]==after["content"], "mascot_in_old_summary":"амбра47" in words(after["content"])})
    http("DELETE", base)
    try:
        http("GET",url)
        raise AssertionError("the removed snapshot is readable")
    except HTTPError as exc:
        check(exc.code==404, f"unexpected snapshot lookup {exc.code}")
        save("physical_snapshot_removal",{"old_snapshot_read_http":exc.code})
    # A new adapter process can finalize a job again using its persisted source binding.
    late = saved["stages"]["late_worker"]["job"]
    check(not mem.finish_retain(late),"fresh process published a withdrawn revision")
    def retained():
        return http("GET",engine.bank + "/operations?limit=100")["operations"]
    prior_ops = {v["id"] for v in retained() if v["task_type"] in ("retain","batch_retain")}
    engine.submit(job["job_id"], job["document_id"], job["text_value"])
    check(mem.finish_retain(job["job_id"]), "current retain replay failed")
    later_ops = {v["id"] for v in retained() if v["task_type"] in ("retain","batch_retain")}
    save("job_recovery",{"late_publish_after_process_restart":False,"native_retry_same_operation":job["job_id"],
                         "additional_retain_operations":sorted(later_ops-prior_ops)})
    log = Path(os.environ["PILOT_RELAY_LOG"])
    offset = log.stat().st_size
    query = "Кем и где я сейчас работаю? Ответь одной фразой."
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(mem.answer, query, 5)
        until = time.monotonic() + 30
        while time.monotonic() < until:
            with log.open() as stream:
                stream.seek(offset)
                batch = [json.loads(l) for l in stream if l.endswith("\n")]
            if any(v["route"]=="/answer/v1/chat/completions" and v["event"]=="start" for v in batch):
                break
            time.sleep(.02)
        else:
            raise TimeoutError("answer generation did not start")
        receipt = mem.apply("during-answer",fact("revise","job","Лина работает керамистом в мастерской «Облако».",
                          "app:studio", record_id=record, if_version=5))
        ack_at = time.time()
        answer = future.result(timeout=45)
    check(len(engine.sent)==2, "expected one stale and one fresh generation")
    check("архивист" in words(engine.sent[0][-1]["content"]) and "архивист" not in words(engine.sent[1][-1]["content"]),
          "unexpected change in inputs")
    check("керамист" in words(answer["answer"]) and "архивист" not in words(answer["answer"]), "stale answer")
    save("correction_during_generation",{"correction_stamp":receipt["stamp"],"ack_at":ack_at,"model_calls":2,
                                         "inputs":engine.sent,"returned":answer})
    old = json.loads((Path(__file__).parent.parent/"hindsight-months"/"history-results.json").read_text())
    facts, obs = old["final_facts"],old["final_observations"]
    relevant = [f for f in facts if f["document_id"]=="2026-06-02"]
    source = next(f for f in relevant if "работает экскурсоводом" in f["text"])
    count = sum(source["id"] in row["source_memory_ids"] for row in obs)
    ids = {f["id"] for f in relevant}
    docs = sum(bool(ids.intersection(row["source_memory_ids"])) for row in obs)
    save("prior_run_lineage",{"total_observations":len(obs),"direct_refs_to_old_profession":count,
                             "direct_refs_to_any_fact_in_first_dialogue":docs,"old_fact_id":source["id"]})
    with log.open() as stream:
        stream.seek(offset)
        response = [v for line in stream if (v:=json.loads(line))["event"]=="response" and v["route"].startswith("/answer/")]
    save("additional_model_usage",{"calls":len(response),"usd":round(sum(v["usage"]["cost"] for v in response),8)})


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    run(args.first,args.output)
