# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["fastembed==0.9.1"]
# ///
"""Report local encoder cosine similarities for the fixed synthetic corpus."""
import json
from pathlib import Path
import numpy as np
from fastembed import TextEmbedding

root = Path(__file__).resolve().parents[3]
data = json.loads((root / 'KnowledgeBase/discovery/experiments/memory-services/corpus.json').read_text())
sources = [item for item in data['sources'] if item['scope'] == 'mira'
           and item['id'] in ('instrument', 'commute', 'usual')]
queries = [item for item in data['queries'] if item['id'] in ('semantic_instrument', 'semantic_commute',
                                                               'semantic_preference', 'unknown_birthplace')]
model = TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')
vectors = list(model.embed([item['text'] for item in sources] + [item['query'] for item in queries]))
for j, query in enumerate(queries):
    values = {source['id']: round(float(np.dot(vectors[i], vectors[len(sources)+j]) /
        (np.linalg.norm(vectors[i]) * np.linalg.norm(vectors[len(sources)+j]))), 4)
        for i, source in enumerate(sources)}
    print(json.dumps({'query':query['id'], 'cosine':values}, ensure_ascii=False))
