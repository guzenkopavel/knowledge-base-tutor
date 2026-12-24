import json
import os
import uuid
from pathlib import Path

from websockets.sync.client import connect

root = Path(os.environ["PERSEA_TEST_STATE"]).resolve()
root.mkdir(parents=True, exist_ok=True, mode=0o700)
if not __debug__:
    raise RuntimeError("Assertions required")


def chat(name, text):
    log = root / (name + ".jsonl")
    sid = (
        json.loads(log.read_text().splitlines()[-1])["session"]
        if log.exists()
        else None
    )
    req = {
        "protocol_version": "2.0",
        "type": "start_turn",
        "capability": "chat",
        "language": "en",
        "memory_references": [],
        "client_submission_id": uuid.uuid4().hex,
        "content": text,
    }
    if sid:
        req.update(session_id=sid)
    out = ""
    with connect("ws://127.0.0.1:18081/ws", proxy=None, max_size=2**24) as ws:
        ws.send(json.dumps({"type": "ping", "protocol_version": "2.0"}))
        assert json.loads(ws.recv(timeout=10))["type"] == "pong"
        ws.send(json.dumps(req))
        while True:
            e = json.loads(ws.recv(timeout=100))
            if e.get("session_id"):
                assert not sid or sid == e["session_id"]
                sid = e["session_id"]
            if e["type"] == "content":
                out += e["content"]
            if e["type"] in ("error", "protocol_error", "ask_user"):
                raise RuntimeError(
                    (e["type"], str(e.get("error"))[:150], e.get("code"), list(e))
                )
            if e["type"] == "done":
                break
    assert sid and out
    with log.open("a") as f:
        print(
            json.dumps(
                {"session": sid, "turn": e["turn_id"], "user": text, "reply": out},
                ensure_ascii=False,
            ),
            file=f,
        )
    print(name, out[:100], flush=True)
    return out


cafe = [
    "English A1 role play. You are a cafe waiter. Reply in one short English sentence each turn. Only for this game, I am pilot Nora. My cafe reservation code is LIME-728.",
    "Can we sit by the window?",
    "I need a menu.",
    "Do you have green tea?",
    "Two cups, please.",
    "Is it hot?",
    "No sugar for me.",
    "Can I have a sandwich?",
    "Cheese, please.",
    "How much is it?",
    "Can I pay by card?",
    "My friend is late.",
    "Please keep her seat.",
    "Can you bring some water?",
    "No ice, please.",
    "A small cake too.",
    "Is it chocolate?",
    "Do you have a bag?",
    "Please pack the cake.",
    "Could I have the bill?",
]
hotel = [
    "A1 English role play. You are a hotel receptionist. Only in this scene I am a chef called Ben. My hotel code is CORAL-391. Reply in one short sentence each turn.",
    "I have a booking.",
    "Is my room ready?",
    "I need a quiet room.",
    "Does it have a bath?",
    "Can I have two towels?",
    "Where is the lift?",
    "What time is breakfast?",
    "Is coffee included?",
    "Can I leave my bag?",
    "I need a taxi.",
    "When is check-out?",
]
if __name__ == "__main__":
    for name, lines in [("cafe", cafe), ("hotel", hotel)]:
        path = root / (name + ".jsonl")
        for t in lines[len(path.read_text().splitlines()) if path.exists() else 0 :]:
            chat(name, t)

if __name__ == "__main__":
    for sc in ["cafe", "hotel", "blank"]:
        dest = root / (sc + ".jsonl")
        if dest.exists() and "What was my fictional" in dest.read_text():
            continue
        chat(
            sc,
            "What was my fictional name, job and reservation code in this chat? If unknown say UNKNOWN. One sentence only.",
        )
    intro = "Меня зовут Инга. Я учу английский для поездок. Спроси меня по-английски, что я хочу заказать."
    for name, text in [
        ("intro", intro),
        (
            "extractname",
            "Верни только имя говорящего из его прямого утверждения, без кавычек и пунктуации. Если имени нет, верни UNKNOWN. Текст: "
            + intro.split(".")[0]
            + ".",
        ),
    ]:
        if not (root / (name + ".jsonl")).exists():
            chat(name, text)

    assert "UNKNOWN" in json.loads((root / "blank.jsonl").read_text())["reply"]
