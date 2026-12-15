"""Bounded provider evidence; a missing label is never a primary-speaker match."""
import math
import re

def finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0

def tokens(text):
    return re.findall(r'\w+', text.casefold())

def speaker_evidence(event):
    words = event.get('words')
    if not isinstance(words, list) or not words or len(words) > 512:
        return combine_evidence([])
    spans, confidence, complete = [], [], True
    texts = []
    for word in words:
        if not isinstance(word, dict):
            complete = False
            continue
        texts.append(str(word.get('text', '')))
        speaker, start, end = word.get('speaker'), word.get('start'), word.get('end')
        if type(speaker) is not int or not 0 <= speaker <= 255 or not finite(start) or not finite(end) or end < start:
            complete = False
            continue
        score = word.get('speaker_confidence')
        confidence.append(score if finite(score) and score <= 1 else None)
        start, end = round(start * 1000), round(end * 1000)
        if spans and spans[-1]['speakerId'] == speaker and start >= spans[-1]['endMs']:
            spans[-1]['endMs'] = end
        else:
            spans.append(dict(speakerId=speaker, startMs=start, endMs=end))
    complete &= tokens(' '.join(texts)) == tokens(event.get('text', ''))
    if len(spans) > 256:
        complete = False
        spans = spans[:256]
    return dict(speakers=sorted({s['speakerId'] for s in spans}), spans=spans,
                complete=bool(complete and spans), overlap=has_overlap(spans),
                confidence=min(confidence) if confidence and None not in confidence else None)

def has_overlap(spans):
    ordered = sorted(spans, key=lambda s:s['startMs'])
    for i, span in enumerate(ordered):
        for other in ordered[i+1:]:
            if other['startMs'] >= span['endMs'] - 10:
                break
            if other['speakerId'] != span['speakerId']:
                return True
    return False

def combine_evidence(parts):
    spans = [s for p in parts for s in p['spans']]
    scores = [p['confidence'] for p in parts]
    return dict(speakers=sorted({s['speakerId'] for s in spans})[:16], spans=spans[:256],
                complete=bool(parts and all(p['complete'] for p in parts) and len(spans)<=256 and len({s['speakerId'] for s in spans})<=16),
                overlap=any(p['overlap'] for p in parts) or has_overlap(spans),
                confidence=min(scores) if scores and None not in scores else None)
