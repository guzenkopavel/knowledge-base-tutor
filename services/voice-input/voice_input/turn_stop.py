"""Keep Smart Turn's acoustic verdict, but never release an unfinished ASR tail."""
import asyncio,re
from .early_review import EarlyReview
from pipecat.frames.frames import (InputAudioRawFrame,InterimTranscriptionFrame,TranscriptionFrame,
    VADUserStartedSpeakingFrame,VADUserStoppedSpeakingFrame)
from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy

class StableTranscriptTurnStopStrategy(TurnAnalyzerUserTurnStopStrategy):
    FINALIZE_DELAY_SECONDS = 1.5
    TAIL_SILENCE_MS = 800

    def __init__(self,pending_audio=lambda:False,text_aware=False,transcript_fallback=False,
                 finalize_pending_audio=None,early_review='off',record_review=None,fast_finalize=False,tail_guard=False,**kwargs):
        super().__init__(**kwargs)
        self.review = EarlyReview(early_review,record_review) if early_review != 'off' else None
        self.pending_audio=pending_audio
        self.pending_transcript=False
        self.had_vad_stop=False
        self.had_vad_start=False
        self.transcript_fallback=transcript_fallback
        self.text_aware=text_aware;self.latest_text='';self.hold=None;self.revision=0
        self.finalize_pending_audio = finalize_pending_audio
        self.tail_guard = tail_guard and early_review == 'active'
        self.silence_ms = None
        self.partial_suffix = False
        self.fast_finalize = fast_finalize and early_review == 'active'
        self.early_final_requested = False
        self.deferred_stop = False
        self.finalize_task = None
        self.finalize_attempted = False
        self.has_interim = False

    def cancel_hold(self):
        self.revision+=1
        if self.hold:self.hold.cancel();self.hold=None

    async def cleanup(self):
        if self.review:self.review.invalidate()
        self.cancel_hold()
        self.cancel_finalize()
        await super().cleanup()

    async def handle_user_turn_started(self):
        if self.review:self.review.reset()
        self.cancel_hold();self.latest_text=''
        self.pending_transcript=False
        self.had_vad_stop=False
        self.had_vad_start=False
        self.cancel_finalize()
        self.finalize_attempted = self.has_interim = False
        await super().handle_user_turn_started()

    async def handle_user_turn_stopped(self):
        if self.review:self.review.exclude()
        self.cancel_finalize()
        self.has_interim = False
        await super().handle_user_turn_stopped()

    async def process_frame(self,frame):
        # Measure actual input silence even if the first partial arrives late or
        # the optional second look excluded a long utterance. Do not commit here.
        if self.tail_guard and self.silence_ms is not None and isinstance(frame,InputAudioRawFrame):
            self.silence_ms += len(frame.audio) * 500 / (frame.sample_rate * frame.num_channels)
        if isinstance(frame,InterimTranscriptionFrame) and frame.text.strip():
            if self.tail_guard:
                self.partial_suffix = incomplete_suffix(frame.text[-64:])
            self.pending_transcript=True
            self.has_interim = True
        elif isinstance(frame,TranscriptionFrame) and frame.text.strip():
            self.pending_transcript=False
            self.latest_text=frame.text.strip()
            self.has_interim = False
            self.cancel_request()
        if isinstance(frame,VADUserStartedSpeakingFrame):
            self.cancel_hold()
            self.had_vad_start=True
            self.cancel_finalize()
            self.finalize_attempted = self.has_interim = False
        if isinstance(frame,VADUserStartedSpeakingFrame) and self.had_vad_stop:
            # A new acoustic burst in the same thought needs its own transcript;
            # the stable prefix before the pause does not cover this audio.
            self.pending_transcript=True
        elif isinstance(frame,VADUserStoppedSpeakingFrame):
            self.had_vad_stop=True
            self.silence_ms = 0
        if self.review:self.review.observe(frame)
        result = await super().process_frame(frame)
        if (self.review and self.had_vad_start and self._vad_stopped and not self._vad_user_speaking
                and not self._turn_complete and self._transcript_finalized and not self.pending_transcript
                and self.review.ready(self._turn_analyzer,self.pending_audio())):
            self._turn_analyzer.clear()
            self._turn_complete=True
            await self._maybe_trigger_user_turn_stopped()
        if self.deferred_stop and not self.in_continuation_window():
            self.deferred_stop = False
            if self._vad_stopped and not self._vad_user_speaking and self._turn_complete and self._transcript_finalized:
                await self._maybe_trigger_user_turn_stopped()
        if self.finalize_pending_audio and not self.finalize_attempted and self.can_finalize():
            early_question = self.fast_finalize and self.had_vad_start and self.review.can_request_final()
            stalled_tail = (self.tail_guard and self.had_vad_start and not self.partial_suffix
                            and self.silence_ms is not None and self.silence_ms >= self.TAIL_SILENCE_MS)
            if early_question or stalled_tail:
                self.cancel_request()
                self.finalize_attempted = True
                self.early_final_requested = early_question
                self.finalize_task = asyncio.create_task(self.finalize_pending_audio())
            elif not self.finalize_task:
                self.finalize_task = asyncio.create_task(self.request_delayed_final())
        return result

    def in_continuation_window(self):
        return (self.early_final_requested and self.review.silence is not None
                and self.review.silence < self.review.MIN_SILENCE_MS)

    async def _handle_prediction_result(self, result):
        if self.review:
            self.review.note_prediction(getattr(result, 'probability', None))
        await super()._handle_prediction_result(result)

    def can_finalize(self):
        return self._vad_stopped and not self._vad_user_speaking and self._turn_complete and self.has_interim and self.pending_audio()

    def cancel_finalize(self):
        self.silence_ms = None
        self.partial_suffix = False
        self.early_final_requested = self.deferred_stop = False
        self.cancel_request()

    def cancel_request(self):
        if self.finalize_task:
            self.finalize_task.cancel()
            self.finalize_task = None

    async def request_delayed_final(self):
        try:
            # Give the provider's endpointer the first chance. Local VAD
            # resuming or a normal final cancels this grace period.
            await asyncio.sleep(self.FINALIZE_DELAY_SECONDS)
            if self.can_finalize():
                self.finalize_attempted = True
                await self.finalize_pending_audio()
        finally:
            if self.finalize_task is asyncio.current_task():
                self.finalize_task = None

    async def _handle_transcription(self,frame):
        if (self.transcript_fallback and frame.finalized and frame.text.strip()
                and not self.had_vad_start and not self.had_vad_stop and not self._vad_user_speaking):
            # Grok can hear quiet speech that local VAD misses. Pipecat's generic
            # fallback assumes completion but waits the whole STT p99 (6 s).
            # Instead ask the same Smart Turn about its buffered real PCM; a
            # provider final alone is never permission to finish the thought.
            self._text=frame.text
            self._transcript_finalized=True
            if not self._turn_complete:
                state,prediction=await self._turn_analyzer.analyze_end_of_turn()
                self._turn_complete=state==EndOfTurnState.COMPLETE
                await self._handle_prediction_result(prediction)
            await self._maybe_trigger_user_turn_stopped()
            return
        await super()._handle_transcription(frame)

    async def trigger_user_turn_stopped(self,*,enable_user_speaking_frames=None):
        if self.review:self.review.report()
        # Pipecat's STT latency fallback can otherwise accept an earlier stable
        # prefix while a newer interim is still awaiting its final fragment.
        if self.pending_transcript or self.pending_audio():return
        if self.in_continuation_window():
            self.deferred_stop = True
            return
        if self.text_aware and incomplete_suffix(self.latest_text):
            if self.hold:return
            revision=self.revision
            async def release():
                try:
                    await asyncio.sleep(1.2)
                    if revision==self.revision and not self.pending_transcript and not self.pending_audio():
                        await super(StableTranscriptTurnStopStrategy,self).trigger_user_turn_stopped(enable_user_speaking_frames=enable_user_speaking_frames)
                finally:
                    if self.hold is asyncio.current_task():self.hold=None
            self.hold=asyncio.create_task(release());return
        await super().trigger_user_turn_stopped(enable_user_speaking_frames=enable_user_speaking_frames)

def incomplete_suffix(text):
    if re.search(r'[?!][\s»\"]*$',text):return False
    words=re.findall(r"[\w'-]+",text.casefold())
    return bool(words and words[-1] in {'и','или','но','потому','чтобы','если','когда','and','or','but','because','if','when'})
