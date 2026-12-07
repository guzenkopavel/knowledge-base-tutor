"""Run native concise retain, repeat, recall, erase, and replay on a synthetic source."""
import json
import os
from uuid import uuid4

from hindsight_retrieval import request
from postgres_control import CORPUS


if __name__ == "__main__":
    corpus = json.loads(CORPUS.read_text())
    row = next(r for r in corpus["sources"] if r["scope"] == "mira" and r["id"] == "instrument")
    bank = os.environ["HINDSIGHT_BANKS_URL"].rstrip("/") + "/lifecycle-" + uuid4().hex
    request("PUT", bank, {})
    request("PATCH", bank + "/config", {"updates": {"retain_extraction_mode": "concise",
                                                   "enable_observations": False}})
    ref = row["id"] + "@" + str(row["rev"])
    body = {"async": False, "items": [{"document_id": ref, "content": row["text"],
                                       "timestamp": row["at"], "context": "Говорит Лина."}]}
    recall = {"query": "На каком инструменте играет Лина?", "max_tokens": 1000,
              "query_timestamp": corpus["now"]}
    for stage in ["retain", "duplicate", "delete", "replay"]:
        if stage == "delete":
            result = request("DELETE", bank + "/documents/" + ref, {})
        else:
            result = request("POST", bank + "/memories", body)
        if not result["success"]:
            raise RuntimeError(stage)
        hits = request("POST", bank + "/memories/recall", recall)["results"]
        print(json.dumps({"stage": stage, "memories": [
            {"document_id": hit["document_id"], "id": hit["id"], "text": hit["text"]} for hit in hits],
            "deleted": result.get("memory_units_deleted")}, ensure_ascii=False), flush=True)
