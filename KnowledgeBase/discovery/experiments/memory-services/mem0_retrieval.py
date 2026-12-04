# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["mem0ai==2.2.1", "fastembed==0.9.1"]
# ///
"""Поиск в Mem0 на тех же исходных текстах, без вызовов генеративной модели."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from postgres_control import CORPUS, permitted_snapshot


def run(directory):
    os.environ["MEM0_DIR"] = directory
    os.environ["MEM0_TELEMETRY"] = "false"
    from mem0 import Memory

    corpus = json.loads(CORPUS.read_text())
    memory = Memory.from_config({
        "history_db_path": str(Path(directory) / "history.db"),
        "embedder": {"provider": "fastembed", "config": {
            "model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            "embedding_dims": 384}},
        "vector_store": {"provider": "qdrant", "config": {
            "path": str(Path(directory) / "vectors"), "embedding_model_dims": 384}},
        # Конструктору нужен клиент LLM. В этом режиме маршрут обязан оставаться неиспользованным.
        "llm": {"provider": "openai", "config": {"api_key": "unused",
                "openai_base_url": "http://127.0.0.1:1/v1"}},
    })
    # Сравнивается только поиск в текущем доступном снимке; права, выбор
    # редакции и дедупликацию здесь выполняет тестовый адаптер до записи.
    snapshot = permitted_snapshot(corpus)
    def partition(scope):
        grants = corpus["scopes"][scope]
        return {"user_id": grants["tenant"] + ":" + grants["user"], "agent_id": grants["persona"]}

    for (scope, source), row in snapshot.items():
        memory.add(row["text"], **partition(scope), infer=False,
                   metadata={"ref": f"{source}@{row['rev']}"})
    search_queries = [q for q in corpus["queries"] if q["kind"] in ("lexical", "paraphrase", "unanswerable")]
    metrics = {}
    for q in search_queries:
        out = memory.search(q["query"], filters=partition(q["scope"]), top_k=3, threshold=0.1)
        refs = [hit["metadata"]["ref"] for hit in out["results"]]
        matched = next((n for n, ref in enumerate(refs, 1) if ref in q["want"]), None)
        if q["kind"] == "unanswerable":
            print(f"{q['id']}: {refs}; empty={not refs}")
            continue
        metrics.setdefault(q["kind"], []).append(matched)
        print(f"{q['id']}: {refs}; rank={matched}")
    for name, ranks in metrics.items():
        print(f"{name} hit@1={ranks.count(1)}/{len(ranks)} hit@3={sum(r is not None for r in ranks)}/{len(ranks)}")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="mem0-ru-trial-") as scratch:
        run(scratch)
