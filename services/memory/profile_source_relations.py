"""Conservative classification of already authorized source comparisons.

This module does not fetch messages or grant access. The caller must pin and
authorize every source, persist dependencies and recheck their lifecycle.
"""
import json


def dependent_pairs(engine, bank, comparisons):
    """Return indexes not explicitly reviewed as independent.

    Batch without truncation. A failed or malformed review aborts publication;
    it must never turn an unreviewed pair into independent evidence.
    """
    if not isinstance(comparisons, list):
        raise ValueError('invalid source comparisons')
    dependent = set()
    offset=0
    while offset < len(comparisons):
        batch=[]
        size=0
        while offset+len(batch) < len(comparisons) and len(batch) < 32:
            item=comparisons[offset+len(batch)]
            # Leave room for the prompt, JSON punctuation and escaping. The
            # Hindsight boundary independently enforces the absolute limit.
            length=len(json.dumps(item,ensure_ascii=False,separators=(',',':')))+1
            if length>150000:
                raise ValueError('source comparison too large')
            if batch and size+length>150000:
                break
            batch.append(item)
            size+=length
        independent = engine.independent_profile_sources(bank, batch)
        if (not isinstance(independent, set)
                or any(type(i) is not int or not 0 <= i < len(batch) for i in independent)):
            raise ValueError('invalid source independence review')
        dependent.update(offset + i for i in range(len(batch)) if i not in independent)
        offset+=len(batch)
    return dependent
