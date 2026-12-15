"""Closed v1 protocol, bounded assistant PCM only; no public/browser access."""
import json

KEYS={'v','type','callId','turnId','segmentId','revision','sampleRate','playedSamples','bytes','text'}
def header(raw):
    if not isinstance(raw,str) or len(raw)>16384:raise ValueError('Invalid header')
    d=json.loads(raw)
    if not isinstance(d,dict) or set(d)!=KEYS:raise ValueError('Invalid fields')
    if type(d['v']) is not int or d['v']!=1 or d['type']!='align' or type(d['sampleRate']) is not int or d['sampleRate']!=16000:raise ValueError('Unsupported version/format')
    if not isinstance(d['callId'],str) or not 1<=len(d['callId'])<=100:raise ValueError('Invalid call')
    if not isinstance(d['text'],str) or not 1<=len(d['text'])<=2000:raise ValueError('Invalid text')
    for k in ('turnId','revision','bytes','playedSamples'):
        if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid integer')
    if type(d['segmentId']) is not int or d['segmentId'] < -1:raise ValueError('Invalid segment')
    if not 0<d['bytes']<=384000 or d['bytes']%2 or d['playedSamples']>d['bytes']//2:raise ValueError('Audio bounds')
    return d

async def receive(socket):
    import asyncio
    async with asyncio.timeout(3):
        h=header(await socket.recv());parts=[];count=0
        while True:
            part=await socket.recv()
            if isinstance(part,str):
                if json.loads(part)!={'v':1,'type':'end'} or count!=h['bytes']:raise ValueError('Truncated PCM')
                return h,b''.join(parts)
            if not part or len(part)>32768 or len(part)%2:raise ValueError('Invalid chunk')
            count+=len(part)
            if count>h['bytes']:raise ValueError('PCM overflow')
            parts.append(part)

def identity(h):return {k:h[k] for k in ('callId','turnId','segmentId','revision')}
