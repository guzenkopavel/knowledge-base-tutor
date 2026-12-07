"""Optional semantic matching of currently authorized explicit corrections."""
import json
import math
import os

from services.memory.embedding_worker import _config
from services.memory.embeddings import Embeddings
from services.memory.lexical_query import has_websearch_constraints


def matching_records(config, query, records):
    """Match corrections in bounded batches without waiting for their index.

    The caller must hold the current subject and source/grant locks through
    the call and must build the response from the same authorized snapshot.
    Only field and value are sent, never source text or superseded revisions.
    """
    options = config.get('embeddings')
    model = _config(config)
    if (not isinstance(options, dict) or options.get('fresh_corrections_enabled') is not True
            or not model or not query or has_websearch_constraints(query)):
        return set()
    threshold = options.get('min_similarity', 0.3)
    if (isinstance(threshold, bool) or not isinstance(threshold, (int, float))
            or not math.isfinite(threshold) or not 0 <= threshold <= 1):
        return set()
    endpoint, key = os.getenv('MEMORY_EMBEDDINGS_URL'), os.getenv('MEMORY_EMBEDDINGS_KEY')
    if not endpoint or not key:
        return set()
    candidates = [item for item in records if item['record_rev'] > 1
                  and item['source_status'] == 'explicit' and item['fact']['kind'] != 'stated_preference']
    if not candidates:
        return set()
    found = set()
    for offset in range(0, len(candidates), 128):
        batch = candidates[offset:offset + 128]
        texts = [json.dumps({'field': item['fact']['field'], 'value': item['fact']['value']},
                            ensure_ascii=False, separators=(',', ':')) for item in batch]
        try:
            vectors = Embeddings(endpoint, key, timeout=3).embed_many([query, *texts], *model)
            normalized = []
            for vector in vectors:
                norm = math.hypot(*vector)
                if not math.isfinite(norm) or norm == 0:
                    return found
                normalized.append([value / norm for value in vector])
            found.update(item['record_id'] for item, vector in zip(batch, normalized[1:])
                         if sum(a * b for a, b in zip(normalized[0], vector)) >= threshold)
        except Exception:
            return found
    return found
