import json

from websockets.sync.client import connect


def topic(m):
    return {
        "name": m["title"],
        "goal": "A1 English. " + ", ".join(m["goals"].values()),
        "modules": [
            {
                "name": l["title"],
                "objective": l["activities"][0]["prompt"],
                "knowledge_points": [
                    {
                        "name": l["title"]
                        + " "
                        + ", ".join(l["activities"][0]["goals"]),
                        "type": "procedure",
                    }
                ],
            }
            for l in m["lessons"]
        ],
    }


def turn(port, request, timeout=90):
    with connect(f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24) as ws:
        ws.send(json.dumps(dict(protocol_version="2.0", **request)))
        while True:
            event = json.loads(ws.recv(timeout=timeout))
            yield event
            if event["type"] in {"error", "protocol_error", "done", "ask_user"}:
                return


def prepare(kp, a):
    return (
        f"Call mastery_quiz immediately. knowledge_point_id={kp}. question_type=open. "
        "Provide a nonempty expected_answer in its separate private argument. "
        "Keep the answer out of the question. Set question to this exact text: "
        f"{a['prompt']} {a['cue']}"
    )
