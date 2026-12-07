# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["psycopg[binary]>=3.2,<4", "fastembed==0.9.1"]
# ///
"""Exact cosine retrieval, with the same allowed snapshot and text encoder as Mem0."""
import json
import os

import psycopg
from fastembed import TextEmbedding

from postgres_control import CORPUS, permitted_snapshot

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def run():
    corpus = json.loads(CORPUS.read_text())
    encoder = TextEmbedding(MODEL)
    with psycopg.connect(os.environ["PILOT_DATABASE_URL"]) as db:
        with db.cursor() as cur:
            cur.execute("CREATE TEMP TABLE episodes (scope text, ref text, embedding vector(384))")
            for (scope, source), row in permitted_snapshot(corpus).items():
                embedding = next(encoder.embed([row["text"]])).tolist()
                cur.execute("INSERT INTO episodes VALUES (%s, %s, %s::vector)",
                            (scope, f"{source}@{row['rev']}", json.dumps(embedding)))
            for q in corpus["queries"]:
                if q["kind"] not in ("lexical", "paraphrase", "unanswerable"):
                    continue
                vector = json.dumps(next(encoder.embed([q["query"]])).tolist())
                cur.execute("""
                    SELECT ref, 1 - (embedding <=> %s::vector) AS score
                    FROM episodes WHERE scope = %s AND 1 - (embedding <=> %s::vector) >= 0.1
                    ORDER BY score DESC, ref LIMIT 3
                """, (vector, q["scope"], vector))
                print(q["id"], json.dumps([(ref, round(score, 4)) for ref, score in cur]))


if __name__ == "__main__":
    run()
