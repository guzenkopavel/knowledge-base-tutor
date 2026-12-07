"""Optional ephemeral semantic matching of an authorized profile projection."""
import math
import os
import json

from services.memory.embedding_worker import _config
from services.memory.embeddings import Embeddings


def matching_indices(config, query, texts):
    options=config.get('embeddings')
    model=_config(config)
    if (not model or not isinstance(options,dict) or options.get('profile_enabled') is not True
            or not query or not texts):
        return set()
    threshold=options.get('min_similarity',0.3)
    if (isinstance(threshold,bool) or not isinstance(threshold,(int,float))
            or not math.isfinite(threshold) or not 0<=threshold<=1):
        return set()
    endpoint,key=os.getenv('MEMORY_EMBEDDINGS_URL'),os.getenv('MEMORY_EMBEDDINGS_KEY')
    if not endpoint or not key:
        return set()
    try:
        vectors=Embeddings(endpoint,key).embed_many([query,*texts],*model)
        normalized=[]
        for vector in vectors:
            norm=math.hypot(*vector)
            if not math.isfinite(norm) or norm==0:
                return set()
            normalized.append([value/norm for value in vector])
        return {i for i,vector in enumerate(normalized[1:])
                if sum(a*b for a,b in zip(normalized[0],vector))>=threshold}
    except Exception:
        # Lexical matching remains available if this optional provider fails.
        return set()


def context_priority(config, body, profile):
    """Rank optional authorized profile blocks before opening the transaction."""
    if profile is None or not body.get('query'):
        return ()
    features=[f for f in profile.features if f['use']!='apply_silently']
    texts=[json.dumps({'field':f['field'],'value':f['value'],'qualifier':f['qualifier']},
                      ensure_ascii=False,separators=(',',':')) for f in features]
    indices=matching_indices(config,body['query'],texts)
    return tuple(features[i]['view_id'] for i in sorted(indices))


def owner_matching_indices(config, query, texts):
    """Match owner-only values only with a separate explicit operator grant."""
    options=config.get('embeddings')
    if not isinstance(options,dict) or options.get('owner_profile_enabled') is not True:
        return set()
    delegated=dict(config,embeddings=dict(options,profile_enabled=True))
    found=set()
    # Owner lists may contain far more than the 128 features of a projection.
    # Keep each provider request bounded; each result is still revalidated by
    # the owner before delivery and no index is persisted.
    for start in range(0,len(texts),128):
        found.update(start+i for i in matching_indices(delegated,query,texts[start:start+128]))
    return found
