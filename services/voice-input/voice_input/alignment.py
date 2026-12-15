"""Bounded proxy to the optional CPU worker; never enters the primary STT queue."""
import asyncio,json
from websockets.asyncio.client import connect
from .protocol import AlignStart

async def available(url,token):
    if not url:return False
    try:
        async with asyncio.timeout(1):
            async with connect(url+'/v1/ready',additional_headers={'Authorization':'Bearer '+token},max_size=16384) as ws:
                data=json.loads(await ws.recv())
                return data.get('v')==1 and data.get('type')=='ready' and data.get('aligner',{}).get('available') is True
    except Exception:return False

async def proxy(socket,url,token):
    try:
        async with asyncio.timeout(3.2):
            raw=await socket.recv()
            if not isinstance(raw,str) or len(raw)>16384:raise ValueError('Invalid header')
            h=AlignStart.model_validate_json(raw)
            if h.bytes%2 or h.playedSamples>h.bytes//2:raise ValueError('Invalid cursor')
            if not url:
                await socket.send(json.dumps({'v':1,'type':'alignment','status':'unsupported',
                    **h.model_dump(include={'callId','turnId','segmentId','revision'})}));return
            async with connect(url+'/v1/align-playback',additional_headers={'Authorization':'Bearer '+token},max_size=16384,max_queue=4) as worker:
                await worker.send(raw);count=0
                while True:
                    part=await socket.recv()
                    if isinstance(part,str):
                        if json.loads(part)!={'v':1,'type':'end'} or count!=h.bytes:raise ValueError('Truncated PCM')
                        await worker.send(part);break
                    if not part or len(part)>32768 or len(part)%2:raise ValueError('Invalid PCM chunk')
                    count+=len(part)
                    if count>h.bytes:raise ValueError('PCM overflow')
                    await worker.send(part)
                result=await worker.recv()
                if not isinstance(result,str):raise ValueError('Invalid result')
                await socket.send(result)
    except Exception:await socket.close(1011,'Alignment unavailable')
