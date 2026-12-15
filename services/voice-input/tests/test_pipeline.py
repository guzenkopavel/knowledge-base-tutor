from types import SimpleNamespace
from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame
from voice_input.pipeline import normalize_transcript, endpoint_text

def test_interim_is_not_endpoint():
    e=normalize_transcript(InterimTranscriptionFrame('Привет.','user','now'),4)
    assert e['type']=='transcript' and e['stable'] is False and e['confidence'] is None

def test_stable_word_is_not_endpoint():
    assert normalize_transcript(TranscriptionFrame('Абинск','user','now'),5)['stable'] is True

def test_endpoint_uses_event_message():
    assert endpoint_text(SimpleNamespace(content='Из Краснодара.'))=='Из Краснодара.'
    assert endpoint_text(SimpleNamespace(content=None))==''

import asyncio
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.frames.frames import VADUserStartedSpeakingFrame,VADUserStoppedSpeakingFrame,TranscriptionFrame
from voice_input.pipeline import VoicePipeline
from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer,EndOfTurnState
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from voice_input.runtime import create_analyzers

async def test_segmented_stt_waits_for_tail_even_when_previous_final_arrives_late():
    from pipecat.frames.frames import InputAudioRawFrame
    from voice_input.whisper_stt import WhisperMLXSTTService

    class CompleteOnSecondStop(CompleteTurn):
        def __init__(self):super().__init__(sample_rate=16000);self.stops=0
        async def analyze_end_of_turn(self):
            self.stops+=1
            return (EndOfTurnState.INCOMPLETE if self.stops==1 else EndOfTurnState.COMPLETE),None

    def analyzers():
        vad,_=create_analyzers();return vad,CompleteOnSecondStop()

    releases=[asyncio.Event(),asyncio.Event()]
    started=[asyncio.Event(),asyncio.Event()]

    class Engine:
        calls=0
        async def transcribe(self,audio,prompt,**kwargs):
            i=self.calls;self.calls+=1;started[i].set()
            await releases[i].wait()
            return {'text':['Проверь','WebSocket и OpenRouter.'][i],'language':'ru'}

    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=lambda:WhisperMLXSTTService(engine=Engine(),segment_gap=0),analyzers_factory=analyzers)
    try:
        await p.start()
        for _ in range(2):
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            await p.task.queue_frame(InputAudioRawFrame(b'\0'*6400,16000,1))
            await asyncio.sleep(.03)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame())
            await asyncio.sleep(.06)
        await asyncio.wait_for(started[0].wait(),1)
        releases[0].set()
        await asyncio.wait_for(started[1].wait(),1)
        await asyncio.sleep(.15)
        assert not [e for e in events if e['type']=='endpoint'], 'the second acoustic segment is still pending'
        releases[1].set()
        await asyncio.sleep(.2)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Проверь WebSocket и OpenRouter.'
    finally:
        for release in releases:release.set()
        await p.close()

async def test_whisper_keeps_short_internal_pauses_in_one_multilingual_decode():
    from pipecat.frames.frames import InputAudioRawFrame
    from voice_input.whisper_stt import WhisperMLXSTTService
    decoded=[]
    class Engine:
        async def transcribe(self,audio,prompt,**kwargs):
            decoded.append(audio)
            return {'text':'Проверь WebSocket и API key.','language':'ru'}
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=lambda:WhisperMLXSTTService(engine=Engine(),segment_gap=.2),analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        for sample in (b'\1\0',b'\2\0'):
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            await p.task.queue_frame(InputAudioRawFrame(sample*3200,16000,1))
            await asyncio.sleep(.03)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame())
            await asyncio.sleep(.06)
        await asyncio.sleep(.35)
        assert len(decoded)==1
        assert b'\1\0'*3200 in decoded[0] and b'\2\0'*3200 in decoded[0]
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Проверь WebSocket и API key.'
    finally:await p.close()
class CompleteTurn(BaseTurnAnalyzer):
    @property
    def speech_triggered(self):return True
    @property
    def params(self):return SmartTurnParams()
    def append_audio(self,buffer,is_speech):return EndOfTurnState.INCOMPLETE
    async def analyze_end_of_turn(self):return EndOfTurnState.COMPLETE,None
    def clear(self):pass

def deterministic_analyzers():
    vad,_=create_analyzers()
    return vad,CompleteTurn(sample_rate=16000)

async def test_text_aware_hold_is_cancelled_by_continuation_and_keeps_one_endpoint(monkeypatch):
    monkeypatch.setenv('VOICE_EOU_MODE','text_aware')
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame());await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('Проверь API and','user','now',finalized=True))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame());await asyncio.sleep(.2)
        assert not [e for e in events if e['type']=='endpoint']
        await p.task.queue_frame(VADUserStartedSpeakingFrame());await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('WebSocket.','user','now',finalized=True))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame());await asyncio.sleep(.25)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Проверь API and WebSocket.'
        await asyncio.sleep(1.05)
        assert len([e for e in events if e['type']=='endpoint'])==1
    finally:await p.close()

async def test_closing_during_text_aware_hold_cannot_emit_a_late_endpoint(monkeypatch):
    monkeypatch.setenv('VOICE_EOU_MODE','text_aware');events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    await p.start()
    await p.task.queue_frame(VADUserStartedSpeakingFrame());await asyncio.sleep(.03)
    await p.task.queue_frame(TranscriptionFrame('I want to check and','user','now',finalized=True))
    await p.task.queue_frame(VADUserStoppedSpeakingFrame());await asyncio.sleep(.1)
    await p.close();await asyncio.sleep(1.25)
    assert not [e for e in events if e['type']=='endpoint']

class FakeSTT(FrameProcessor):
    async def process_frame(self,frame,direction):
        await super().process_frame(frame,direction)
        await self.push_frame(frame,direction)

import pytest
@pytest.mark.parametrize('diarization',[False,True])
async def test_grok_without_vad_finishes_instead_of_waiting_for_next_utterance(diarization):
    # The real user trace had Grok finals but no local VAD until the next phrase.
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers,diarization=diarization,stt_provider="grok")
    try:
        await p.start()
        from pipecat.frames.frames import STTMetadataFrame
        # Match the real Grok service's final-transcript safety budget.
        await p.task.queue_frame(STTMetadataFrame(service_name='GrokSTTService',ttfs_p99_latency=6.0))
        await p.task.queue_frame(TranscriptionFrame('Стоп, дай мне договорить.','user','now',finalized=True,
            result={'audioStartMs':0,'audioEndMs':600,'fullCoverage':True}))
        for _ in range(30):
            if any(e['type']=='endpoint' for e in events):break
            await asyncio.sleep(.05)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Стоп, дай мне договорить.'
        assert not [e for e in events if e['type']=='vad'], 'fallback is not fabricated VAD'
    finally:await p.close()

async def test_diarized_stt_only_final_still_needs_smart_turn_completion():
    from pipecat.frames.frames import STTMetadataFrame
    class CompleteOnThirdFinal(CompleteTurn):
        calls=0
        async def analyze_end_of_turn(self):
            self.calls+=1
            return (EndOfTurnState.COMPLETE if self.calls>=3 else EndOfTurnState.INCOMPLETE),None
    def analyzers():
        vad,_=create_analyzers()
        return vad,CompleteOnThirdFinal(sample_rate=16000)
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=analyzers,diarization=True)
    try:
        await p.start()
        await p.task.queue_frame(STTMetadataFrame(service_name='GrokSTTService',ttfs_p99_latency=6.0))
        await p.task.queue_frame(TranscriptionFrame('Я хочу проверить','user','now',finalized=True))
        await asyncio.sleep(.2)
        assert not [e for e in events if e['type']=='endpoint']
        await p.task.queue_frame(TranscriptionFrame('WebSocket','user','now',finalized=True))
        await asyncio.sleep(.2)
        assert not [e for e in events if e['type']=='endpoint']
        await p.task.queue_frame(TranscriptionFrame('и API.','user','now',finalized=True))
        for _ in range(30):
            if any(e['type']=='endpoint' for e in events):break
            await asyncio.sleep(.05)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Я хочу проверить WebSocket и API.'
        assert not [e for e in events if e['type']=='vad']
    finally:await p.close()

async def test_real_aggregator_emits_one_endpoint_and_closes():
    events=[]
    async def emit(e):events.append(e)
    pipeline=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    try:
        await pipeline.start()
        await pipeline.task.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.sleep(.05)
        await pipeline.task.queue_frame(TranscriptionFrame('Абинск','user','now',finalized=True))
        await pipeline.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(.15)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Абинск'
        await pipeline.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(.05)
        assert len([e for e in events if e['type']=='endpoint'])==1
    finally:
        await pipeline.close();await pipeline.close()
    assert pipeline.runner is None

async def test_mute_restarts_single_pipeline_and_invalidates_old_callbacks():
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT)
    await p.start()
    await p.feed(b'\0'*960);await asyncio.sleep(.05)
    before=p.audio_ms
    await p.mute(True);assert p.runner is None
    await p.feed(b'\0'*960);assert p.audio_ms>before
    await p.mute(False);assert p.offset==p.audio_ms
    await p.close();assert p.runner is None

async def test_capture_gaps_invalidate_pending_input_without_fabricating_silence():
    import pytest
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.feed(b'\0'*960,start_sample=24000)
        assert p.offset==1000 and p.audio_ms==1020
        uid=p.ensure_id();generation=p.generation
        await p.feed(b'\0'*960,start_sample=48000)
        assert p.generation>generation and p.offset==2000 and p.audio_ms==2020
        assert not p.pending and any(e['type']=='empty_turn' and e['utteranceId']==uid for e in events)
        with pytest.raises(ValueError):await p.feed(b'\0'*960,start_sample=0)
        await p.mute(True)
        await p.feed(b'\0'*960,start_sample=48480)
        await p.mute(False)
        assert p.offset==2040
    finally:await p.close()

async def test_backlog_is_bounded():
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT)
    await p.start()
    p.queued_bytes=64000
    import pytest
    with pytest.raises(ValueError):await p.feed(b'\0'*9600)
    assert events[-1]['code']=='overload'
    await p.close()

async def test_resume_catches_up_a_buffered_audio_burst_without_false_overload():
    from pipecat.frames.frames import InputAudioRawFrame
    received=bytearray()
    class RecordingSTT(FakeSTT):
        async def process_frame(self,frame,direction):
            if isinstance(frame,InputAudioRawFrame):received.extend(frame.audio)
            await super().process_frame(frame,direction)
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=RecordingSTT,analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.mute(True)
        await p.feed(b'\0'*960)
        await p.mute(False)
        peak=0
        # 2.5 seconds buffered during reconnect, delivered without real-time gaps.
        async with asyncio.timeout(2):
            for _ in range(125):
                await p.feed(b'\0'*960)
                peak=max(peak,p.queued_bytes)
            while p.queued_bytes:await asyncio.sleep(.01)
        assert not [e for e in events if e['type']=='error']
        assert peak<=64000
        # Allow the real resampler's small pending filter tail.
        assert 76800<=len(received)<=80000 and not any(received)
    finally:await p.close()

async def test_temporarily_blocked_input_waits_for_space_without_dropping_audio():
    from pipecat.frames.frames import InputAudioRawFrame
    entered,release=asyncio.Event(),asyncio.Event()
    received=bytearray()
    class BlockedSTT(FakeSTT):
        async def process_frame(self,frame,direction):
            if isinstance(frame,InputAudioRawFrame):
                entered.set();await release.wait();received.extend(frame.audio)
            await super().process_frame(frame,direction)
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=BlockedSTT,analyzers_factory=deterministic_analyzers)
    producer=None
    async def produce():
        for _ in range(125):await p.feed(b'\0'*960)
    try:
        await p.start()
        producer=asyncio.create_task(produce())
        await asyncio.wait_for(entered.wait(),1)
        await asyncio.sleep(.03)
        assert not producer.done(),'a short stall must apply backpressure instead of ending input'
        assert p.queued_bytes<=64000
        release.set()
        async with asyncio.timeout(2):
            await producer
            while p.queued_bytes:await asyncio.sleep(.01)
        assert 76800<=len(received)<=80000 and not any(received)
        assert not [e for e in events if e['type']=='error']
    finally:
        release.set()
        if producer:await asyncio.gather(producer,return_exceptions=True)
        await p.close()

async def test_closing_wakes_a_blocked_audio_producer_without_emitting_overload():
    from pipecat.frames.frames import InputAudioRawFrame
    entered,release=asyncio.Event(),asyncio.Event()
    class BlockedSTT(FakeSTT):
        async def process_frame(self,frame,direction):
            if isinstance(frame,InputAudioRawFrame):entered.set();await release.wait()
            await super().process_frame(frame,direction)
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=BlockedSTT,analyzers_factory=deterministic_analyzers)
    producer=closing=None
    async def produce():
        for _ in range(125):await p.feed(b'\0'*960)
    try:
        await p.start()
        producer=asyncio.create_task(produce())
        await asyncio.wait_for(entered.wait(),1);await asyncio.sleep(.03)
        assert not producer.done()
        closing=asyncio.create_task(p.close())
        await asyncio.wait_for(producer,.2)
        release.set()
        await closing
        assert p.queued_bytes==0
        assert not [e for e in events if e['type']=='error']
    finally:
        release.set()
        if producer:await asyncio.gather(producer,return_exceptions=True)
        if closing:await asyncio.gather(closing,return_exceptions=True)
        await p.close()

async def test_endpoint_waits_for_latest_partial_to_stabilize_after_an_internal_pause():
    class CompleteOnSecondStop(CompleteTurn):
        def __init__(self):super().__init__(sample_rate=16000);self.stops=0
        async def analyze_end_of_turn(self):
            self.stops+=1
            return (EndOfTurnState.INCOMPLETE if self.stops==1 else EndOfTurnState.COMPLETE),None
    def analyzers():
        vad,_=create_analyzers();return vad,CompleteOnSecondStop()
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=analyzers)
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('Мне нужно','user','now'))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(.05)
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await p.task.queue_frame(InterimTranscriptionFrame('два билета.','user','now'))
        # Match the observed ordering: the partial reached the aggregator before VAD stop.
        await asyncio.sleep(.03)
        await p.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(.15)
        assert not [e for e in events if e['type']=='endpoint'], 'ASR tail is still pending'
        await p.task.queue_frame(TranscriptionFrame('два билета.','user','now'))
        await asyncio.sleep(.1)
        endpoints=[e for e in events if e['type']=='endpoint']
        assert len(endpoints)==1 and endpoints[0]['text']=='Мне нужно два билета.'
        assert len({e['utteranceId'] for e in events if e['type']=='transcript'})==1
    finally:await p.close()

async def test_missing_asr_tail_times_out_without_submitting_old_prefix():
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('Мне нужно','user','now'))
        await p.task.queue_frame(InterimTranscriptionFrame('два билета.','user','now'))
        # Match the observed ordering: the partial reached the aggregator before VAD stop.
        await asyncio.sleep(.03)
        await p.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(5.2)
        assert not [e for e in events if e['type']=='endpoint']
        assert len([e for e in events if e['type']=='empty_turn'])==1
        # The bounded watchdog frees this turn; the next real question still works.
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('Абинск','user','now',finalized=True))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.sleep(.15)
        assert [e['text'] for e in events if e['type']=='endpoint']==['Абинск']
    finally:await p.close()

def test_local_sample_ranges_use_capture_time_with_generation_offset():
    frame=TranscriptionFrame('Stop','user','now',result={'audioStartMs':100,'audioEndMs':600})
    e=normalize_transcript(frame,7,5000)
    assert (e['startMs'],e['endMs'])==(5100,5600)
    assert e['confidence'] is None


def test_long_transcript_and_endpoint_keep_every_character():
    text='НАЧАЛО '+('Проверяем русский English API. '*250)+' КОНЕЦ'
    for frame in [InterimTranscriptionFrame(text,'user','now'),TranscriptionFrame(text,'user','now')]:
        assert normalize_transcript(frame,1)['text']==text
        frame.result={'audioStartMs':0,'audioEndMs':90000}
        assert normalize_transcript(frame,1)['text']==text
    assert endpoint_text(SimpleNamespace(content=text))==text


def test_oversized_endpoint_is_not_a_truncated_valid_endpoint():
    import pytest
    with pytest.raises(ValueError,match='слишком длин'):
        endpoint_text(SimpleNamespace(content='я'*65537))


async def test_cumulative_overflow_emits_explicit_error_and_never_a_prefix_endpoint():
    from voice_input.limits import INPUT_TOO_LONG
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame());await asyncio.sleep(.03)
        await p.task.queue_frame(TranscriptionFrame('я'*40000,'user','now',finalized=True))
        await p.task.queue_frame(TranscriptionFrame('я'*40000,'user','now',finalized=True))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame());await asyncio.sleep(.2)
        assert any(e['type']=='error' and e['message']==INPUT_TOO_LONG for e in events)
        assert not any(e['type']=='endpoint' for e in events)
    finally:await p.close()

async def test_same_sample_vad_edges_with_distinct_frame_ids():
    events = []
    async def emit(e): events.append(e)
    p = VoicePipeline('', [], emit, stt_factory=FakeSTT, analyzers_factory=deterministic_analyzers)
    for frame in [VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame, VADUserStartedSpeakingFrame]:
        await p.observe(frame())
        await p.observe(frame())
    assert [e['phase'] for e in events if e['type']=='vad'] == ['start', 'stop', 'start']

@pytest.mark.parametrize('mode,complete,expected',[('active',False,1),('shadow',False,0),('off',False,0),('active',True,1)])
async def test_review_uses_one_stop_strategy(monkeypatch,mode,complete,expected):
    from pipecat.frames.frames import InputAudioRawFrame
    class FirstPass(CompleteTurn):
        async def analyze_end_of_turn(self):
            return (EndOfTurnState.COMPLETE if complete else EndOfTurnState.INCOMPLETE),None
    calls=[]
    def predict(analyzer):
        calls.append(analyzer)
        decision=asyncio.get_running_loop().create_future()
        decision.set_result((EndOfTurnState.COMPLETE,None))
        return decision
    monkeypatch.setattr('voice_input.early_review.predict_snapshot',predict)
    events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('',[],emit,stt_factory=FakeSTT,stt_provider='grok',early_review=mode,
        analyzers_factory=lambda:(create_analyzers()[0],FirstPass(sample_rate=16000)))
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame());await asyncio.sleep(.04)
        await p.task.queue_frame(TranscriptionFrame('Как дела?','user','now',finalized=True,
            result={'audioStartMs':0,'audioEndMs':600,'fullCoverage':True}))
        await asyncio.sleep(.04)
        await p.task.queue_frame(VADUserStoppedSpeakingFrame());await asyncio.sleep(.08)
        assert len([e for e in events if e['type']=='endpoint'])==int(complete)
        for _ in range(38):
            await p.task.queue_frame(InputAudioRawFrame(bytes(640),16000,1))
        await asyncio.sleep(.25)
        assert len(calls)==int(not complete and mode!='off')
        assert len([e for e in events if e['type']=='endpoint'])==expected
    finally:
        await p.close()
