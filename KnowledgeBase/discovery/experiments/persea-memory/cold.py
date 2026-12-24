import json
import uuid

from dialog import chat, root

for who, scene in [
    ("student", "cafe"),
    ("student", "hotel"),
    ("student", ""),
    ("control", "cafe"),
]:
    packets = json.loads((root / (who + scene + ".json")).read_text())
    blocks = {}
    for p in packets[:2]:
        for b in p["blocks"]:
            if b["text"].startswith("{") and b.get("evidence"):
                item = json.loads(b["text"])
                if (b["area"], item["field"]) in {
                    ("profile", "music.instrument"),
                    ("relation", "format"),
                    ("scene", "reservation"),
                }:
                    blocks[item["field"]] = item["value"]
    name = "cold" + who + scene + uuid.uuid4().hex[:10]
    question = (
        "Only use these test data. Return just reservation (fiction), format and music.instrument exactly. For any missing field put UNKNOWN. No tools. Data: "
        + json.dumps(blocks, ensure_ascii=False)
    )
    out = chat(name, question)
    for mark, expected in [
        ("LIME-728", who == "student" and scene == "cafe"),
        ("CORAL-391", who == "student" and scene == "hotel"),
        ("альт", who == "student"),
        ("Маяк-42", who == "student"),
    ]:
        assert (mark in out) == expected, (name, mark)
    print("PASS", name)
