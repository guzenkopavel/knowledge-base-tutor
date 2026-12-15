import json
import pytest
from voice_input.__main__ import VoiceService
from voice_input.protocol import parse_command,validate_pcm

class FakePipeline:
    audio_ms=0
    instances=[]
    def __init__(self,*args):self.closed=0;self.__class__.instances.append(self)
    async def start(self):pass
    async def feed(self,data):self.audio_ms+=len(data)//48
    async def mute(self,value):pass
    async def close(self):self.closed+=1
class Socket:
    def __init__(self,messages):self.messages=iter(messages);self.sent=[];self.code=None
    async def recv(self):return next(self.messages)
    def __aiter__(self):return self
    async def __anext__(self):
        try:return next(self.messages)
        except StopIteration:raise StopAsyncIteration
    async def send(self,message):self.sent.append(json.loads(message))
    async def close(self,code,reason):self.code=code
START=json.dumps(dict(v=1,type='start',callId='x',sampleRate=24000,keyterms=[]))
async def test_diarization_is_negotiated_only_for_opted_in_v2():
    options=[]
    class DiarizedPipeline(FakePipeline):
        def __init__(self,*args,**kwargs):
            super().__init__(*args);options.append(kwargs)
    service=VoiceService('test',DiarizedPipeline)
    raw=dict(v=2,type='start',callId='speakers',sampleRate=24000,keyterms=[],diarization=True)
    socket=Socket([json.dumps(raw)]);socket.subprotocol='voice-input.v2'
    await service.handle(socket)
    assert options==[{'diarization':True}]
    assert socket.sent[0]['capabilities']['speakerDiarizationV1'] is True
    raw['v']=1
    legacy=Socket([json.dumps(raw)]);await service.handle(legacy)
    assert legacy.code==1011 and len(options)==1
async def test_disconnect_releases_pipeline_and_slot():
    service=VoiceService('test',FakePipeline);socket=Socket([START,b'\0'*960])
    await service.handle(socket)
    assert service.active == 0 and FakePipeline.instances[-1].closed==1
    assert socket.sent[0]['type']=='ready'
async def test_second_start_is_rejected():
    service=VoiceService('test',FakePipeline);socket=Socket([START,START]);await service.handle(socket)
    assert socket.code==1011 and service.active == 0
async def test_busy_rejected():
    service=VoiceService('test',FakePipeline,max_calls=1);await service.slots.acquire();socket=Socket([]);await service.handle(socket)
    assert socket.code==1013

def test_protocol_bounds():
    for value in [b'x',b'\0'*131074]:
        with pytest.raises(ValueError):validate_pcm(value)
    with pytest.raises(ValueError):parse_command(START[:-1]+',"key":"secret"}')

def test_capture_clock_is_negotiated_and_strict():
    raw=json.dumps(dict(v=2,type='input_audio',startSample=480,pcm='AAAA'))
    assert parse_command(raw,2).startSample==480
    with pytest.raises(ValueError):parse_command(raw)
    with pytest.raises(ValueError):parse_command(raw.replace('480','-1'),2)
    with pytest.raises(ValueError):parse_command(raw.replace('480','true'),2)
    with pytest.raises(ValueError):parse_command(raw[:-1]+',"clock":1}',2)

async def test_real_websocket_auth_and_busy_lifecycle():
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed
    from voice_input.__main__ import handle_authenticated
    service=VoiceService('test',FakePipeline,max_calls=1)
    async def handle(socket):await handle_authenticated(socket,service,'token')
    async with serve(handle,'127.0.0.1',0,origins=[None],max_size=131072) as server:
        url='ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async with connect(url) as unauthorized:
            with pytest.raises(ConnectionClosed):await unauthorized.recv()
            assert unauthorized.close_code==1008
        async with connect(url,additional_headers={'Authorization':'Bearer token'}) as valid:
            await valid.send(START);assert json.loads(await valid.recv())['type']=='ready'
            async with connect(url,additional_headers={'Authorization':'Bearer token'}) as busy:
                with pytest.raises(ConnectionClosed):await busy.recv()
                assert busy.close_code==1013
            await valid.send(json.dumps(dict(v=1,type='end')))
        import asyncio
        await asyncio.sleep(.05)
        assert service.active == 0

async def test_parallel_websockets_isolate_audio_mute_events_and_cleanup():
    import asyncio
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed
    class IsolatedPipeline(FakePipeline):
        def __init__(self,key,terms,emit):
            super().__init__();self.emit=emit;self.muted=False
        async def feed(self,data):
            self.audio_ms+=len(data)//48
            await self.emit(dict(type='transcript',utteranceId=1,text=str(data[0]),stable=True,confidence=1,startMs=None,endMs=None))
        async def mute(self,value):self.muted=value
    service=VoiceService('test',IsolatedPipeline,max_calls=2)
    async with serve(service.handle,'127.0.0.1',0) as server:
        url='ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async with connect(url) as a,connect(url) as b:
            for socket,call_id in [(a,'alpha'),(b,'beta')]:
                await socket.send(START.replace('"x"',json.dumps(call_id)))
                assert json.loads(await socket.recv())['callId']==call_id
            first,second=IsolatedPipeline.instances[-2:]
            assert first is not second and service.active==2
            async with connect(url) as full:
                with pytest.raises(ConnectionClosed):await full.recv()
                assert full.close_code==1013
            await a.send(bytes([10])*960);await b.send(bytes([20])*1920)
            ea,eb=json.loads(await a.recv()),json.loads(await b.recv())
            assert (ea['callId'],ea['text'],ea['audioMs'],ea['seq'])==('alpha','10',20,2)
            assert (eb['callId'],eb['text'],eb['audioMs'],eb['seq'])==('beta','20',40,2)
            await a.send(json.dumps(dict(v=1,type='mute',muted=True)))
            await a.send(json.dumps(dict(v=1,type='end')))
            await a.wait_closed()
            assert first.muted and first.closed==1 and second.closed==0 and not second.muted
            assert service.active==1
            await b.send(bytes([30])*960)
            assert json.loads(await b.recv())['text']=='30'
            async with connect(url) as replacement:
                await replacement.send(START)
                assert json.loads(await replacement.recv())['type']=='ready'
        for _ in range(20):
            if service.active==0:break
            await asyncio.sleep(.01)
        assert service.active==0

async def test_replacement_waits_for_closing_pipeline_without_exceeding_capacity():
    import asyncio
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect
    closing=asyncio.Event();allow_close=asyncio.Event()
    class SlowClose(FakePipeline):
        async def close(self):
            closing.set();await allow_close.wait();await super().close()
    service=VoiceService('test',SlowClose,max_calls=1)
    async with serve(service.handle,'127.0.0.1',0) as server:
        url='ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async with connect(url) as first:
            await first.send(START);await first.recv()
            await first.send(json.dumps(dict(v=1,type='end')));await closing.wait()
            try:
                async with connect(url) as next_call:
                    await next_call.send(START)
                    waiting=asyncio.create_task(next_call.recv())
                    await asyncio.sleep(.05)
                    assert not waiting.done() and service.active==1
                    allow_close.set()
                    assert json.loads(await asyncio.wait_for(waiting,1))['type']=='ready'
                    assert service.active==1
            finally:allow_close.set()

async def test_new_and_legacy_clients_negotiate_without_extending_strict_v1():
    from websockets.asyncio.server import serve
    from websockets.asyncio.client import connect
    from voice_input.__main__ import select_subprotocol
    service=VoiceService('test',FakePipeline)
    async with serve(service.handle,'127.0.0.1',0,subprotocols=['voice-input.v2'],select_subprotocol=select_subprotocol) as server:
        url='ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        for version in (1,2):
            async with connect(url,subprotocols=['voice-input.v2'] if version==2 else None) as socket:
                await socket.send(START.replace('"v": 1','"v": '+str(version)))
                ready=json.loads(await socket.recv())
                assert ready['v']==version
                assert ('capabilities' in ready)==(version==2)


def test_outbound_long_text_limits_match_the_browser_including_unicode():
    from voice_input.protocol import VoiceEnvelope, Hypothesis
    from voice_input.limits import MAX_UTTERANCE_CHARS
    base=dict(v=1,callId='long',seq=1,audioMs=200000,utteranceId=1)
    text='я'*MAX_UTTERANCE_CHARS
    assert VoiceEnvelope.validate_python({**base,'type':'endpoint','text':text,'reason':'smart_turn'}).text==text
    assert Hypothesis.model_validate({**base,'v':2,'type':'hypothesis','inputEpoch':0,'revision':1,'text':text,'stablePrefix':text,'full':True,'startMs':0,'endMs':200000}).text==text
    for oversized in ('я'*(MAX_UTTERANCE_CHARS+1),'😀'*(MAX_UTTERANCE_CHARS//2+1)):
        with pytest.raises(ValueError):
            VoiceEnvelope.validate_python({**base,'type':'endpoint','text':oversized,'reason':'smart_turn'})
