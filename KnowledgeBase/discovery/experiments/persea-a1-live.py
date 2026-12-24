"""Run against a dedicated local DeepTutor 37d9d984 server, with synthetic learners only."""
import argparse
import json
from pathlib import Path
import time
import uuid

import httpx
from websockets.sync.client import connect


COURSE = {
    "name": "Persea A1 · Café and Hotel",
    "goal": ("Use English to ask politely for an item in a café and hotel, then "
             "understand and specify the quantity. Explain in Russian on request."),
    "modules": [
        {"name": "1. At the café", "objective": "Order tea or water politely without a prompt",
         "knowledge_points": [{"name": "Make a polite request for an item", "type": "procedure"}]},
        {"name": "2. At the hotel", "objective": "Transfer the request to a hotel and specify quantity",
         "knowledge_points": [{"name": "Understand and specify how many towels", "type": "procedure"}]},
    ],
}


def stream(port, request, log):
    start = time.monotonic()
    with log.open("x", encoding="utf-8") as out, connect(
        f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24
    ) as ws:
        ws.send(json.dumps({"type": "ping", "protocol_version": "2.0"}))
        if json.loads(ws.recv(timeout=10))["type"] != "pong":
            raise RuntimeError("DeepTutor ping failed")
        ws.send(json.dumps({"protocol_version": "2.0", **request}))
        previous = ""
        while True:
            remaining = 420 - (time.monotonic() - start)
            if remaining <= 0:
                raise TimeoutError("Check the turn before retrying")
            e = json.loads(ws.recv(timeout=remaining))
            if e["type"] == "thinking":
                continue
            if e["type"] in ("error", "protocol_error"):
                raise RuntimeError(f"Server returned {e['type']} for turn {e.get('turn_id')}")
            out.write(json.dumps(e, ensure_ascii=False) + "\n")
            out.flush()
            kind = e["type"]
            if kind != previous or kind == "tool_result":
                print(round(time.monotonic() - start, 2), kind, e.get("source"),
                      e.get("session_id"), e.get("turn_id"), str(e.get("content"))[:140], flush=True)
            previous = kind
            if kind == "ask_user":
                raise RuntimeError(f"{kind}: inspect {log}")
            if kind == "done":
                return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18081)
    parser.add_argument("--state", type=Path, required=True, help="Private directory outside the repository")
    parser.add_argument("--session")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--submission")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--create", action="store_true")
    action.add_argument("--replay", metavar="TURN")
    action.add_argument("--ask", metavar="TEXT")
    action.add_argument("--answer", nargs=2, metavar=("QUESTION", "TEXT"))
    action.add_argument("--skip", metavar="QUESTION")
    args = parser.parse_args()
    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    ref = args.state / "path.txt"
    url = f"http://127.0.0.1:{args.port}/api/mastery-paths"
    with httpx.Client(trust_env=False, timeout=30) as api:
        if args.create:
            # Reserve before POST. A lost response requires reconciliation, not another POST.
            with ref.open("x") as out:
                response = api.post(url + "/topics", json=COURSE)
                response.raise_for_status()
                out.write(response.json()["path_id"])
        path = ref.read_text().strip()
        if not path:
            raise RuntimeError("Reconcile GET /topics before continuing")
        endpoint = f"{url}/topics/{path}"
        before = api.get(endpoint).raise_for_status().json()
        print("path", path, "revision", before["path_revision"], flush=True)
        if args.replay:
            request = dict(type="subscribe_turn", turn_id=args.replay, after_seq=args.after)
        elif args.ask or args.answer or args.skip:
            if (args.answer or args.skip) and not args.session:
                parser.error("Use the session that issued the question")
            request = dict(
                type="start_turn", capability="mastery_path", workspace_mode="mastery_path",
                mastery_path_id=path, mastery_session_mode="study", language="en",
                client_submission_id=args.submission or uuid.uuid4().hex,
                memory_references=[], content=args.ask or "Skip this question.",
            )
            if args.session:
                request["session_id"] = args.session
            if args.answer:
                qid, reply = args.answer
                request.update(content=reply, mastery_answer={"question_id": qid, "text": reply})
            if args.skip:
                request["mastery_skip"] = {"question_id": args.skip}
        else:
            request = None
        if request:
            log = args.state / f"{time.time_ns()}.jsonl"
            print("events", log, "submission", request.get("client_submission_id"), flush=True)
            stream(args.port, request, log)
        current = api.get(endpoint).raise_for_status().json()
        print("counts", current["map"]["counts"], "reviews", len(current["reviews"]))
        for module in current["map"]["modules"]:
            for point in module["knowledge_points"]:
                print(point["id"], point["name"], point["status"], point["mastery"])
        print("next", current["next"])
        progress = api.get(f"{url}/progress/{path}").raise_for_status().json()
        for attempt in progress.get("quiz_attempts", []):
            print({key: attempt.get(key) for key in (
                "question_id", "is_correct", "independent", "assistance_used", "voided"
            )})


if __name__ == "__main__":
    main()
