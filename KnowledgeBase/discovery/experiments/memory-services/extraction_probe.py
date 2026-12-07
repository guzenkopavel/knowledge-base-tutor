"""Probe native extraction stages on the same synthetic conversation in fresh state."""
import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent


def conversation():
    data = json.loads((HERE / "corpus.json").read_text())
    labels = {row["source"] for row in data["profile_expectations"]} - {"pause"}
    return [row for row in data["sources"] if row["scope"] == "mira" and row["id"] in labels]


def hindsight(rows):
    bank = os.environ["HINDSIGHT_BANK_URL"].rstrip("/")
    transcript = "\n".join(f"[{row['at']}] Лина (user): {row['text']}" for row in rows)
    body = {"content": transcript, "timestamp": rows[0]["at"], "context": "Лина беседует с Мирой.",
            "retain_extraction_mode": "concise"}
    req = Request(bank + "/memories/dry-run-extract", data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=180) as response:
        result = json.load(response)
    return {key: result[key] for key in ("facts", "chunks", "usage") if key in result}


async def memobase(rows):
    from memobase_server.controllers.modal.chat.entry_summary import entry_chat_summary
    from memobase_server.controllers.modal.chat.extract import extract_topics
    from memobase_server.env import ProfileConfig
    from memobase_server.models.blob import ChatBlob, OpenAICompatibleMessage
    from memobase_server.models.response import UserProfilesData

    messages = [OpenAICompatibleMessage(role="user", alias="Лина", content=row["text"],
                                        created_at=row["at"]) for row in rows]
    blob = ChatBlob(created_at=datetime.fromisoformat(rows[0]["at"]), messages=messages)
    config, empty = ProfileConfig(), UserProfilesData(profiles=[])
    summary = await entry_chat_summary("lina", "default", [blob], config, empty)
    if not summary.ok():
        raise RuntimeError(summary.msg())
    extraction = await extract_topics("lina", "default", summary.data(), config, empty)
    if not extraction.ok():
        raise RuntimeError(extraction.msg())
    facts = extraction.data()
    return {"summary": summary.data(), "proposals": [
        {"value": value, **attributes}
        for value, attributes in zip(facts["fact_contents"], facts["fact_attributes"], strict=True)
    ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("hindsight", "memobase"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = conversation()
    result = hindsight(rows) if args.engine == "hindsight" else asyncio.run(memobase(rows))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
