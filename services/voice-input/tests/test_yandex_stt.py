import asyncio
import grpc
import pytest
from yandex.cloud.ai.stt.v3 import stt_pb2 as p, stt_service_pb2_grpc as g
from pipecat.frames.frames import (TranscriptionFrame, InterimTranscriptionFrame,
    VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame, InputAudioRawFrame)
from voice_input.pipeline import VoicePipeline, normalize_transcript
from test_pipeline import deterministic_analyzers
from voice_input.yandex_stt import YandexSTTService, transcript_frame


def response(kind,text,start,end):
    update=p.AlternativeUpdate(alternatives=[p.Alternative(text=text,start_time_ms=start,end_time_ms=end)])
    return p.StreamingResponse(**{kind:update})


def test_speechkit_partial_and_final_keep_timestamps_without_invented_confidence():
    partial=transcript_frame(response('partial','в абин',100,800))
    assert isinstance(partial,InterimTranscriptionFrame)
    final=transcript_frame(response('final','в абинск',100,1000))
    assert isinstance(final,TranscriptionFrame)
    assert normalize_transcript(final,3,2000)==dict(type='transcript',utteranceId=3,text='в абинск',
        stable=True,confidence=None,startMs=2100,endMs=3000)
    assert transcript_frame(p.StreamingResponse(final_refinement=p.FinalRefinement(
        normalized_text=p.AlternativeUpdate(alternatives=[p.Alternative(text='В Абинск.')])))) is None
    assert transcript_frame(response('final','',0,0)) is None


class Recognition(g.RecognizerServicer):
    def __init__(self):self.requests=[];self.auth=[];self.closed=asyncio.Event()
    async def RecognizeStreaming(self,requests,context):
        self.auth.append(dict(context.invocation_metadata()).get('authorization'))
        try:
            initial=await anext(requests);self.requests.append(initial)
            yield p.StreamingResponse(status_code=p.StatusCode(code_type=1))
            count=0
            async for r in requests:
                self.requests.append(r);count+=1
                if count==1:yield response('partial','из краснодара в абин',0,200)
                if count==2:
                    yield response('final','из краснодара в абинск',0,400)
                    yield p.StreamingResponse(final_refinement=p.FinalRefinement(
                        normalized_text=p.AlternativeUpdate(alternatives=[p.Alternative(text='Из Краснодара в Абинск.')])) )
        finally:self.closed.set()


async def server(monkeypatch,servicer):
    grpc_server=grpc.aio.server();g.add_RecognizerServicer_to_server(servicer,grpc_server)
    port=grpc_server.add_insecure_port('127.0.0.1:0');await grpc_server.start()
    monkeypatch.setattr(grpc.aio,'secure_channel',lambda *args,**kw:grpc.aio.insecure_channel(f'127.0.0.1:{port}'))
    return grpc_server


async def test_streaming_stt_delivers_one_complete_turn_and_cancels_rpc(monkeypatch):
    recognizer=Recognition();grpc_server=await server(monkeypatch,recognizer);events=[]
    async def emit(e):events.append(e)
    pipeline=VoicePipeline('test-key',[],emit,stt_factory=lambda:YandexSTTService(api_key='test-key'),
        analyzers_factory=deterministic_analyzers)
    try:
        await pipeline.start()
        await pipeline.task.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.sleep(.03)
        for _ in range(2):
            await pipeline.task.queue_frame(InputAudioRawFrame(audio=b'\0'*6400,sample_rate=16000,num_channels=1))
        await asyncio.sleep(.05)
        await pipeline.task.queue_frame(VADUserStoppedSpeakingFrame())
        for _ in range(40):
            if any(e['type']=='endpoint' for e in events):break
            await asyncio.sleep(.025)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='из краснодара в абинск'
        assert [e['text'] for e in events if e['type']=='transcript']==['из краснодара в абин','из краснодара в абинск']
        options=recognizer.requests[0].session_options.recognition_model
        assert options.model=='general' and list(options.language_restriction.language_code)==['ru-RU']
        assert options.audio_format.raw_audio.sample_rate_hertz==16000
        assert options.audio_format.raw_audio.audio_channel_count==1
        classifier=recognizer.requests[0].session_options.eou_classifier
        assert classifier.WhichOneof('Classifier')=='external_classifier'
        assert recognizer.auth==['Api-Key test-key']
    finally:
        await pipeline.close();await asyncio.wait_for(recognizer.closed.wait(),1)
        await grpc_server.stop(0)
    assert pipeline.runner is None


async def test_permission_error_does_not_expose_key_in_voice_event(monkeypatch):
    class Denied(g.RecognizerServicer):
        async def RecognizeStreaming(self,requests,context):
            await anext(requests)
            yield p.StreamingResponse(status_code=p.StatusCode(code_type=1))
            await context.abort(grpc.StatusCode.PERMISSION_DENIED,'do not expose test-secret-key')
    grpc_server=await server(monkeypatch,Denied());events=[]
    async def emit(e):events.append(e)
    pipeline=VoicePipeline('test-secret-key',[],emit,
        stt_factory=lambda:YandexSTTService(api_key='test-secret-key'),analyzers_factory=deterministic_analyzers)
    try:
        await pipeline.start()
        for _ in range(40):
            if any(e['type']=='error' for e in events):break
            await asyncio.sleep(.025)
        assert any(e['type']=='error' and e['code']=='stt' for e in events)
        assert 'test-secret-key' not in str(events)
    finally:await pipeline.close();await grpc_server.stop(0)


async def test_initial_permission_failure_is_sanitized_before_pipecat_logs_it(monkeypatch):
    class DeniedAtStart(g.RecognizerServicer):
        async def RecognizeStreaming(self,requests,context):
            await anext(requests)
            await context.abort(grpc.StatusCode.PERMISSION_DENIED,'test-secret-in-provider-details')
            if False:yield
    from pipecat.processors.frame_processor import FrameProcessorSetup
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.utils.asyncio.task_manager import TaskManager
    grpc_server=await server(monkeypatch,DeniedAtStart())
    service=YandexSTTService(api_key='test-key')
    try:
        setup=FrameProcessorSetup(clock=SystemClock(),task_manager=TaskManager(),pipeline_worker=None)
        with pytest.raises(RuntimeError,match='SpeechKit') as error:await service.setup(setup)
        assert 'test-secret-in-provider-details' not in str(error.value)
    finally:await service.cleanup();await grpc_server.stop(0)


async def test_stream_renews_after_complete_turn_without_losing_timeline(monkeypatch):
    recognizer=Recognition();grpc_server=await server(monkeypatch,recognizer);events=[]
    monkeypatch.setattr(YandexSTTService,'MAX_STREAM_SECONDS',.3,raising=False)
    async def emit(e):events.append(e)
    pipeline=VoicePipeline('test-key',[],emit,stt_factory=lambda:YandexSTTService(api_key='test-key'),
        analyzers_factory=deterministic_analyzers)
    try:
        await pipeline.start()
        for turn in range(2):
            await pipeline.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            for _ in range(2):
                await pipeline.task.queue_frame(InputAudioRawFrame(audio=b'\0'*6400,sample_rate=16000,num_channels=1))
            await asyncio.sleep(.05)
            await pipeline.task.queue_frame(VADUserStoppedSpeakingFrame())
            for _ in range(60):
                if len(recognizer.auth)>=turn+2:break
                await asyncio.sleep(.025)
            assert len(recognizer.auth)==turn+2
        assert [e['text'] for e in events if e['type']=='endpoint']==[
            'из краснодара в абинск','из краснодара в абинск']
        finals=[e for e in events if e['type']=='transcript' and e['stable']]
        assert [(e['startMs'],e['endMs']) for e in finals]==[(0,400),(400,800)]
        assert not [e for e in events if e['type']=='error']
    finally:await pipeline.close();await grpc_server.stop(0)


async def test_stalled_audio_write_is_bounded_and_cancels_stream(monkeypatch):
    class Stalled:
        cancelled=False
        async def write(self,request):await asyncio.Event().wait()
        def cancel(self):self.cancelled=True
    monkeypatch.setattr(YandexSTTService,'WRITE_TIMEOUT_SECONDS',.03,raising=False)
    service=YandexSTTService(api_key='test-key');stream=Stalled();service._stream=stream;frames=[]
    async def push(frame,*args):frames.append(frame)
    monkeypatch.setattr(service,'push_frame',push)
    await asyncio.wait_for(anext(service.run_stt(b'\0'*640)),.5)
    assert stream.cancelled
    assert len(frames)==1 and 'SpeechKit' in frames[0].error


async def test_local_vad_finalizes_asr_segments_but_smart_turn_owns_complete_thought(monkeypatch):
    from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
    from test_pipeline import CompleteTurn
    class PausedThought(CompleteTurn):
        calls=0
        async def analyze_end_of_turn(self):
            self.calls+=1
            return (EndOfTurnState.INCOMPLETE if self.calls==1 else EndOfTurnState.COMPLETE),None
    def analyzers():
        vad,_=deterministic_analyzers();return vad,PausedThought(sample_rate=16000)
    class FinalOnEou(g.RecognizerServicer):
        eous=0
        async def RecognizeStreaming(self,requests,context):
            await anext(requests)
            yield p.StreamingResponse(status_code=p.StatusCode(code_type=1))
            async for r in requests:
                if r.WhichOneof('Event')=='chunk':
                    text='мне из' if self.eous==0 else 'краснодара в абинск'
                    yield response('partial',text,0,200)
                elif r.WhichOneof('Event')=='eou':
                    text='мне из' if self.eous==0 else 'краснодара в абинск'
                    self.eous+=1
                    yield response('final',text,0,400)
    recognizer=FinalOnEou();grpc_server=await server(monkeypatch,recognizer);events=[]
    async def emit(e):events.append(e)
    pipeline=VoicePipeline('test-key',[],emit,stt_factory=lambda:YandexSTTService(api_key='test-key'),
        analyzers_factory=analyzers)
    try:
        await pipeline.start()
        for turn in range(2):
            await pipeline.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            await pipeline.task.queue_frame(InputAudioRawFrame(audio=b'\0'*6400,sample_rate=16000,num_channels=1))
            await asyncio.sleep(.05)
            assert recognizer.eous==turn
            await pipeline.task.queue_frame(VADUserStoppedSpeakingFrame())
            for _ in range(40):
                if recognizer.eous==turn+1:break
                await asyncio.sleep(.025)
            assert recognizer.eous==turn+1
            await asyncio.sleep(.08)
            if turn==0:assert not [e for e in events if e['type']=='endpoint']
        endpoints=[e['text'] for e in events if e['type']=='endpoint']
        assert endpoints==['мне из краснодара в абинск']
    finally:await pipeline.close();await grpc_server.stop(0)
