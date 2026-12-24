import asyncio
import numpy as np
from collections import deque
from pipecat.frames.frames import (InputAudioRawFrame, InterimTranscriptionFrame, TranscriptionFrame,
    VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame, UserSpeakingFrame, ErrorFrame, MetricsFrame)
from pipecat.processors.frame_processor import FrameProcessor, FrameDirection
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.task import PipelineTask, PipelineParams
from pipecat.pipeline.runner import PipelineRunner
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregator, LLMUserAggregatorParams
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.transcriptions.language import Language
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.turns.user_start.vad_user_turn_start_strategy import VADUserTurnStartStrategy
from pipecat.turns.user_start.transcription_user_turn_start_strategy import TranscriptionUserTurnStartStrategy
from .turn_stop import StableTranscriptTurnStopStrategy
from .laughter import is_laughter, load_model
from .runtime import create_analyzers, PcmResampler
from .hypothesis import HypothesisAssembler
from .diarization import combine_evidence
from .limits import checked_text, UtteranceTooLong, INPUT_TOO_LONG

def endpoint_text(message): return checked_text((message.content or '').strip())
def normalize_transcript(frame,utterance_id,offset=0):
    result=getattr(frame,'result',None)
    if isinstance(result,dict) and 'audioStartMs' in result:
        return {'type':'transcript','utteranceId':utterance_id,'text':checked_text(frame.text),
            'stable':isinstance(frame,TranscriptionFrame),'confidence':None,
            'startMs':result['audioStartMs']+offset,'endMs':result['audioEndMs']+offset}
    if result is not None and hasattr(result,'WhichOneof'):
        event=result.WhichOneof('Event')
        alternatives=getattr(result,event).alternatives if event in ('partial','final') else []
        best=alternatives[0] if alternatives else None
        return {'type':'transcript','utteranceId':utterance_id,'text':checked_text(frame.text),
            'stable':isinstance(frame,TranscriptionFrame),'confidence':None,
            'startMs':best.start_time_ms+offset if best else None,
            'endMs':best.end_time_ms+offset if best else None}
    alternatives=getattr(getattr(getattr(frame,'result',None),'channel',None),'alternatives',None) or []
    best=alternatives[0] if alternatives else None
    words=getattr(best,'words',None) or []
    return {'type':'transcript','utteranceId':utterance_id,'text':checked_text(frame.text),
        'stable':isinstance(frame,TranscriptionFrame),'confidence':getattr(best,'confidence',None),
        'startMs':round(words[0].start*1000+offset) if words else None,
        'endMs':round(words[-1].end*1000+offset) if words else None}

class EvidenceTap(FrameProcessor):
    def __init__(self,owner):
        super().__init__(); self.owner=owner; self.generation=owner.generation
    async def process_frame(self,frame,direction):
        await super().process_frame(frame,direction)
        if self.generation==self.owner.generation:
            if isinstance(frame, (InterimTranscriptionFrame, TranscriptionFrame)) and self.owner.audio_ms < self.owner.ignore_laugh_tail_until:
                return
            # The aggregator broadcasts separate VAD frames upstream and downstream.
            # Count only the downstream edge in the sink, but forward both directions.
            if direction != FrameDirection.UPSTREAM or not isinstance(frame,(VADUserStartedSpeakingFrame,VADUserStoppedSpeakingFrame)):
                await self.owner.observe(frame)
        await self.push_frame(frame,direction)

class EvidenceSink(FrameProcessor):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.generation=owner.generation
    async def process_frame(self,frame,direction):
        await super().process_frame(frame,direction)
        if self.generation==self.owner.generation:
            if isinstance(frame,InputAudioRawFrame):
                self.owner.queued_bytes=max(0,self.owner.queued_bytes-len(frame.audio))
                self.owner.audio_drained.set()
            await self.owner.observe(frame)
        # Lifecycle frames must reach PipelineTask's sink.
        await self.push_frame(frame,direction)

class VoicePipeline:
    AUDIO_BACKLOG_BYTES = 64000
    AUDIO_DRAIN_TIMEOUT_SECONDS = 1
    def __init__(self,key,terms,emit,*,laughter=False,live_laughter=False,diarization=False,stt_factory=None,analyzers_factory=create_analyzers,stt_provider='deepgram',stt_model=None,early_review='off'):
        self.early_review=early_review if stt_provider=='grok' and not diarization else 'off'
        self.review_result={}
        self.diarization=diarization
        if diarization and stt_provider!='grok' and not stt_factory:
            raise ValueError('Diarization requires Grok STT')
        self.key=key; self.terms=terms; self.emit=emit; self.stt_factory=stt_factory
        self.live_laughter = live_laughter
        self.vad_active = False
        self.last_laugh_check_ms = -1000
        self.laughter_model = load_model() if laughter else None
        self.recent_pcm = bytearray()
        self.vad_start_ms = 0
        self.laughing = False
        self.last_vad_ms = self.last_endpoint_ms = -1
        self.last_edge = None
        self.sound_start_ms = None
        self.last_sound_ms = 0
        self.ignore_laugh_tail_until = 0
        self.stt_provider=stt_provider;self.stt_model=stt_model
        self.analyzers_factory=analyzers_factory; self.audio_samples=0; self.offset=0
        self.utterance_id=0; self.pending=False; self.completed=deque(maxlen=128)
        self.seen=deque(maxlen=512); self.task=None; self.runner=None; self.closed=False
        self.generation=0; self.muted=False; self.last_activity=-100; self.stable=False; self.queued_bytes=0; self.watchdog=False; self.clip_samples=0; self.window_samples=0
        self.audio_drained=asyncio.Event()
    @property
    def audio_ms(self): return round(self.audio_samples/24)
    def ensure_id(self):
        if not self.pending:
            self.review_result.clear()
            self.speaker_parts=[]
            self.hypothesis=HypothesisAssembler()
            self.laughing = False
            self.stop_sample = None
            self.vad_start_ms = self.audio_ms
            self.utterance_id+=1; self.pending=True; self.stable=False; self.watchdog=False
        return self.utterance_id
    async def observe(self,frame):
        if self.closed or self.muted or frame.id in self.seen: return
        self.seen.append(frame.id)
        if isinstance(frame,MetricsFrame):
            for metric in frame.data:
                ms=getattr(metric,'e2e_processing_time_ms',None)
                if ms is not None: await self.emit({'type':'metric','name':'smart_turn_ms','value':round(ms,2)})
        elif isinstance(frame,ErrorFrame):
            self.pending=False
            await self.emit({'type':'error','code':'stt','message':INPUT_TOO_LONG if frame.error==INPUT_TOO_LONG else 'Распознавание речи недоступно. Повторите звонок.'})
        elif isinstance(frame,(InterimTranscriptionFrame,TranscriptionFrame)) and frame.text.strip():
            self.ensure_id()
            self.stable |= isinstance(frame,TranscriptionFrame)
            try:
                event=normalize_transcript(frame,self.utterance_id,self.offset)
                result=getattr(frame,'result',None)
                h=self.hypothesis.observe(frame.text,final=isinstance(frame,TranscriptionFrame),
                    full=isinstance(result,dict) and result.get('fullCoverage',False),start=event['startMs'],end=event['endMs'])
            except UtteranceTooLong:
                self.pending=False
                await self.emit({'type':'error','code':'protocol','message':INPUT_TOO_LONG})
                return
            await self.emit(event)
            if self.diarization and isinstance(frame,TranscriptionFrame):
                evidence=result.get('speakerEvidence') if isinstance(result,dict) else None
                if len(self.speaker_parts)<256:
                    self.speaker_parts.append(evidence or combine_evidence([]))
                else:
                    self.speaker_parts[-1]=combine_evidence([])
            await self.emit({'type':'hypothesis','inputEpoch':self.generation,'utteranceId':self.utterance_id,**h})
        elif isinstance(frame,(VADUserStartedSpeakingFrame,VADUserStoppedSpeakingFrame,UserSpeakingFrame)):
            if isinstance(frame,UserSpeakingFrame):
                if self.audio_ms-self.last_activity<100: return
                self.last_activity=self.audio_ms; phase='activity'
            else: phase='start' if isinstance(frame,VADUserStartedSpeakingFrame) else 'stop'
            if phase != 'activity':
                edge = (self.generation, self.audio_samples, phase)
                if self.last_edge == edge:
                    return
                self.last_edge = edge
            self.vad_active = phase != 'stop'
            self.stop_sample = None if self.vad_active else self.audio_samples
            self.last_vad_ms = self.audio_ms
            if phase!='stop':
                self.ignore_laugh_tail_until = 0
                self.ensure_id()
                if phase=='start' and self.hypothesis.text:
                    self.hypothesis.invalidate()
                    await self.emit({'type':'hypothesis','inputEpoch':self.generation,'utteranceId':self.utterance_id,
                        'revision':self.hypothesis.revision,'text':self.hypothesis.text,'full':False,'stablePrefix':'',
                        'startMs':self.hypothesis.start,'endMs':self.audio_ms})
            fresh_laughter = False
            if phase == 'stop' and self.pending and self.laughter_model is not None:
                size = max(8000, (self.audio_ms - self.vad_start_ms + 400) * 32)
                generation, uid = self.generation, self.utterance_id
                laughing = await asyncio.to_thread(is_laughter, self.laughter_model, bytes(self.recent_pcm[-size:]))
                if generation != self.generation or not self.pending or uid != self.utterance_id:
                    return
                self.laughing |= laughing
                fresh_laughter = laughing
            if self.pending:
                cue = {'acousticCue':'laughter'} if self.live_laughter and fresh_laughter else {}
                await self.emit({'type':'vad','phase':phase,'utteranceId':self.utterance_id,**cue})
    async def start(self):
        self.generation+=1; generation=self.generation
        self.offset=self.audio_ms; self.resampler=PcmResampler(24000)
        vad,smart=self.analyzers_factory()
        if self.stt_factory:self.stt=self.stt_factory()
        elif self.stt_provider=='vosk':
            from .vosk_stt import VoskSTTService
            self.stt = VoskSTTService()
        elif self.stt_provider=='whisper-mlx':
            from .whisper_stt import WhisperMLXSTTService
            import os
            gap = 0.75 if os.getenv("WHISPER_SHORT_LOOKAHEAD") == "1" else 1.0
            self.stt = WhisperMLXSTTService(terms=self.terms, segment_gap=gap)
        elif self.stt_provider=='yandex':
            from .yandex_stt import YandexSTTService
            self.stt=YandexSTTService(api_key=self.key,model=self.stt_model or 'general')
        elif self.stt_provider=='grok':
            from .grok_stt import GrokSTTService, DEFAULT_MODEL
            self.stt=GrokSTTService(api_key=self.key,model=self.stt_model or DEFAULT_MODEL,terms=self.terms,diarize=self.diarization)
        elif self.stt_provider=='deepgram':
            self.stt=DeepgramSTTService(api_key=self.key,sample_rate=16000,
                settings=DeepgramSTTService.Settings(model=self.stt_model or 'nova-3',language=Language.RU,
                    interim_results=True,punctuate=True,keyterm=self.terms,endpointing=False,utterance_end_ms=None))
        else:raise ValueError('Unsupported STT provider')
        context=LLMContext([])
        pending_audio=getattr(self.stt,'has_pending_audio',lambda:False)
        discard_audio=getattr(self.stt,'discard_pending_audio',lambda:None)
        import os
        quiet_fallback = self.diarization or self.stt_provider == 'grok'
        stop_strategy=StableTranscriptTurnStopStrategy(
            tail_guard=(self.stt_provider == 'grok' and not self.diarization
                        and os.environ.get('GROK_STT_TAIL_GUARD') == '1'),
            fast_finalize=os.environ.get('GROK_STT_FAST_FINALIZE')=='1',
            early_review=self.early_review,record_review=self.review_result.update,
            turn_analyzer=smart,wait_for_transcript=True,pending_audio=pending_audio,
            text_aware=os.environ.get('VOICE_EOU_MODE')=='text_aware',transcript_fallback=quiet_fallback,
            finalize_pending_audio=getattr(self.stt,'finalize_pending_audio',None))
        aggregator=LLMUserAggregator(context,params=LLMUserAggregatorParams(vad_analyzer=vad,
            user_idle_timeout=0,user_turn_stop_timeout=5,user_turn_strategies=UserTurnStrategies(
                start=[VADUserTurnStartStrategy(enable_interruptions=False),
                    *([TranscriptionUserTurnStartStrategy(enable_interruptions=False)] if quiet_fallback else [])],
                stop=[stop_strategy])))
        self.aggregator=aggregator
        @aggregator.event_handler('on_user_turn_stopped')
        async def stopped(agg,strategy,message):
            if generation!=self.generation or self.closed: return
            uid=self.utterance_id
            if not self.pending or uid in self.completed: return
            self.last_endpoint_ms = self.audio_ms
            self.completed.append(uid); self.pending=False
            # The five-second watchdog is an explicit failure to finish ASR,
            # not permission to answer from the prefix preceding a missing tail.
            incomplete=strategy is None and (stop_strategy.pending_transcript or pending_audio())
            try:
                text='' if incomplete else endpoint_text(message)
            except UtteranceTooLong:
                discard_audio()
                await self.emit({'type':'error','code':'protocol','message':INPUT_TOO_LONG})
                return
            if incomplete:discard_audio()
            event = {'type':'endpoint','utteranceId':uid,'text':text,'reason':'watchdog' if self.watchdog else 'smart_turn'} if text else {'type':'empty_turn','utteranceId':uid}
            if text and self.diarization:
                evidence=combine_evidence(self.speaker_parts)
                evidence['spans']=[{**s,'startMs':s['startMs']+self.offset,'endMs':s['endMs']+self.offset} for s in evidence['spans']]
                event['speakerEvidence']={'inputEpoch':generation,**evidence}
            await self.emit({**event, **({'acousticCue':'laughter'} if self.laughing else {})})
            context.set_messages(context.get_messages()[-4:])
        @aggregator.event_handler('on_user_turn_stop_timeout')
        async def timeout(agg):
            if generation!=self.generation or self.closed: return
            self.watchdog=True
            if self.pending and (not self.stable or pending_audio()) and self.utterance_id not in self.completed:
                discard_audio()
                await self.emit({'type':'empty_turn','utteranceId':self.utterance_id, **({'acousticCue':'laughter'} if self.laughing else {})})
                self.last_endpoint_ms = self.audio_ms
                self.completed.append(self.utterance_id);self.pending=False
        self.task=PipelineTask(Pipeline([EvidenceTap(self),self.stt,EvidenceTap(self),aggregator,EvidenceSink(self)]),
            params=PipelineParams(audio_in_sample_rate=16000),idle_timeout_secs=None)
        ready=asyncio.Event()
        @self.task.event_handler('on_pipeline_started')
        async def started(task,frame): ready.set()
        self.runner=asyncio.create_task(PipelineRunner(handle_sigint=False).run(self.task))
        await asyncio.wait_for(ready.wait(),7)
        # Pipecat can pass StartFrame even after a processor's setup failed.
        # A local pipeline event alone must not authorize an unconnected STT.
        if not self.stt.is_usable:
            raise RuntimeError('STT: не удалось подготовить распознавание речи.')
    async def detect_unvoiced_laugh(self, pcm):
        # Silero detects speech. A standalone laugh can produce no VAD frames,
        # even when ASR guesses a word. Evaluate one short burst after silence.
        if not pcm:
            return
        samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
        now = self.audio_ms
        if np.mean(samples * samples) > (32768 * .012) ** 2:
            if self.sound_start_ms is None:
                self.ignore_laugh_tail_until = 0
                self.sound_start_ms = max(0, now - round(len(samples)/16))
            self.last_sound_ms = now
            return
        start = self.sound_start_ms
        if start is None or now - self.last_sound_ms < 360:
            return
        self.sound_start_ms = None
        if not 240 <= self.last_sound_ms - start <= 2600 or max(self.last_vad_ms, self.last_endpoint_ms) >= start:
            return
        size = (now - start + 80) * 32
        generation = self.generation
        matched = await asyncio.to_thread(is_laughter, self.laughter_model, bytes(self.recent_pcm[-size:]))
        if not matched or self.closed or self.muted or generation != self.generation or max(self.last_vad_ms, self.last_endpoint_ms) >= start:
            return
        uid = self.ensure_id()
        self.pending = False
        self.completed.append(uid)
        self.last_endpoint_ms = now
        self.ignore_laugh_tail_until = now + 2000
        # A speech recognizer may have guessed a word without a VAD turn.
        # Prevent that text from becoming a prefix of the next spoken turn.
        await self.aggregator.reset()
        await self.emit({'type':'empty_turn', 'utteranceId':uid, 'acousticCue':'laughter', 'cueStartMs':start})

    async def detect_live_laugh(self):
        if (not self.pending or self.laughing or self.last_vad_ms < self.vad_start_ms
                or (not self.vad_active and self.audio_ms-self.last_vad_ms>800)
                or self.audio_ms-self.last_laugh_check_ms < 350):
            return
        self.last_laugh_check_ms = self.audio_ms
        uid, generation = self.utterance_id, self.generation
        size = min(48000, (self.audio_ms-self.vad_start_ms+100)*32)
        matched = await asyncio.to_thread(is_laughter, self.laughter_model, bytes(self.recent_pcm[-size:]))
        if (matched and self.pending and uid == self.utterance_id
                and generation == self.generation and not self.closed and not self.muted):
            self.laughing = True
            await self.emit({'type':'vad','phase':'activity' if self.vad_active else 'stop','utteranceId':uid,'acousticCue':'laughter'})

    async def feed(self,data,*,start_sample=None):
        if start_sample is not None:
            if start_sample<self.audio_samples:raise ValueError('Capture clock regressed')
            if start_sample!=self.audio_samples:
                if self.audio_samples:
                    from loguru import logger
                    logger.warning('Capture gap invalidates input: {} -> {} samples',self.audio_samples,start_sample)
                    if self.pending:await self.emit({'type':'empty_turn','utteranceId':self.utterance_id})
                    await self._stop()
                    self.audio_samples=start_sample
                    if not self.closed and not self.muted:await self.start()
                else:
                    self.audio_samples=start_sample;self.offset=self.audio_ms
        self.audio_samples+=len(data)//2
        if self.closed or self.muted: return
        samples=np.frombuffer(data,dtype='<i2')
        self.clip_samples+=int(np.count_nonzero((samples>=32700)|(samples<=-32700)))
        self.window_samples+=len(samples)
        if self.window_samples>=24000:
            await self.emit({'type':'metric','name':'input_clipping','value':round(self.clip_samples/self.window_samples,6)})
            self.clip_samples=0;self.window_samples=0
        pcm=self.resampler.feed(data)
        if self.laughter_model is not None:
            self.recent_pcm.extend(pcm)
            del self.recent_pcm[:-96000]
            if self.live_laughter:
                await self.detect_live_laugh()
            await self.detect_unvoiced_laugh(pcm)
        # A reconnect can leave a short burst in the WebSocket receive buffer.
        # queue_frame() need not yield: let consumers drain instead of mistaking
        # fast replay for a stalled engine. Keep both memory and waiting bounded.
        generation=self.generation
        try:
            async with asyncio.timeout(self.AUDIO_DRAIN_TIMEOUT_SECONDS):
                while self.queued_bytes+len(pcm)>self.AUDIO_BACKLOG_BYTES:
                    self.audio_drained.clear()
                    await self.audio_drained.wait()
                    if generation!=self.generation or self.closed or self.muted:return
        except TimeoutError:
            await self.emit({'type':'error','code':'overload','message':'Речевой движок не успевает обработать аудио.'})
            raise ValueError('Audio backlog exceeded') from None
        self.queued_bytes+=len(pcm)
        if pcm: await self.task.queue_frame(InputAudioRawFrame(audio=pcm,sample_rate=16000,num_channels=1))
    async def _stop(self):
        self.generation+=1
        self.audio_drained.set()
        if self.task:
            await self.task.cancel(); self.task=None
        if self.runner:
            try: await asyncio.wait_for(self.runner,3)
            except (TimeoutError,asyncio.CancelledError): pass
            self.runner=None
        self.sound_start_ms = None
        self.ignore_laugh_tail_until = 0
        self.vad_active = False
        self.recent_pcm.clear()
        self.pending=False; self.queued_bytes=0; self.audio_drained.set()
    async def mute(self,value):
        if self.muted==value: return
        self.muted=value
        await self._stop()
        if not value and not self.closed: await self.start()
    async def close(self):
        if self.closed:return
        self.closed=True
        await self._stop()
