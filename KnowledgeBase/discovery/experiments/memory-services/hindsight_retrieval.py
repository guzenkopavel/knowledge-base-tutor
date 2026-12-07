"""Compare Hindsight chunks recall over the same permitted snapshot as Mem0."""
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from postgres_control import CORPUS, permitted_snapshot


def request(method, url, body):
    req = Request(url, method=method, data=json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=180) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"{method} HTTP {exc.code}: {exc.read().decode()[:500]}") from exc


def run():
    corpus = json.loads(CORPUS.read_text())
    banks = {}
    prefix = uuid4().hex[:12]
    for scope in corpus["scopes"]:
        bank = os.environ["HINDSIGHT_BANKS_URL"].rstrip("/") + f"/pilot-{prefix}-{scope}"
        banks[scope] = bank
        request("PUT", bank, {})
        request("PATCH", bank + "/config", {"updates": {"retain_extraction_mode": "chunks",
                                                        "enable_observations": False}})
    groups = {scope: [] for scope in banks}
    for (scope, source), row in permitted_snapshot(corpus).items():
        groups[scope].append({"document_id": f"{source}@{row['rev']}",
                              "content": row["text"], "timestamp": row["at"]})
    for scope, items in groups.items():
        result = request("POST", banks[scope] + "/memories", {"items": items, "async": False})
        if result.get("success") is not True:
            raise RuntimeError(f"retain failed: {result}")
    for q in corpus["queries"]:
        if q["kind"] not in ("lexical", "paraphrase", "unanswerable"):
            continue
        result = request("POST", banks[q["scope"]] + "/memories/recall",
                         {"query": q["query"], "query_timestamp": corpus["now"],
                          "max_tokens": 2000})
        refs = [hit["document_id"] for hit in result["results"][:3]]
        print(q["id"], json.dumps(refs))


if __name__ == "__main__":
    run()
