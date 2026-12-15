"""Opt-in second look at a single short Grok final. The normal stop strategy owns commit."""
import asyncio
import re

from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.frames.frames import (InputAudioRawFrame, InterimTranscriptionFrame,
    TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)


def predict_snapshot(analyzer):
    # Pipecat 1.10 analyze_end_of_turn() clears the live buffer on success.
    # Run only its read-only inference on a snapshot, on the same single worker.
    # An incompatible analyzer disables this optional path.
    return asyncio.get_running_loop().run_in_executor(
        analyzer._model_executor, analyzer._process_speech_segment, list(analyzer._audio_buffer))


class EarlyReview:
    REQUEST_FINAL_MS = 350
    MIN_SILENCE_MS = 650
    MAX_ONSET_MS = 200
    # Give a strongly negative first pass more real audio on longer split
    # phrases. These pilot values schedule the single recheck, never its verdict.
    SHORT_PHRASE_WORDS = 6
    EXTENDED_SILENCE_MS = 1350
    LOW_COMPLETION_SCORE = .1
    # Allow two Silero windows (512 samples each at 16 kHz) at a VAD edge.
    EDGE_TOLERANCE_MS = 64

    def __init__(self, mode, record):
        self.mode = mode
        self.record = record
        self.future = None
        # Grok timestamps span the whole input connection, including prior turns.
        self.audio_ms = 0
        self.reset()

    def reset(self):
        self.invalidate()
        self.status = 'ordinary'
        self.silence = None
        self.final = False
        self.excluded = False
        self.attempted = False
        self.speech_ms = 0
        self.first_pause_ms = None
        self.resumed_ms = None
        self.last_speech_ms = None
        self.observed_ms = None
        self.word_count = 0
        self.strongly_incomplete = False
        self.interim = None

    def can_request_final(self):
        # A partial can be a punctuated guess about just the first few words.
        # Compare its provider clock with the last VAD edge in the same PCM.
        # A first pause can be the switch to a quoted phrase in another
        # language. Only a stitched question already covering a restart gets
        # the shorter request window.
        delay = self.MIN_SILENCE_MS if self.resumed_ms is None else self.REQUEST_FINAL_MS
        if (self.mode != 'active' or self.excluded or self.final or self.interim is None
                or self.silence is None or self.silence < delay):
            return False
        text, result = self.interim
        if not isinstance(result, dict) or result.get('fullCoverage') is not True:
            return False
        start, end = result.get('audioStartMs'), result.get('audioEndMs')
        return (type(start) is int and type(end) is int and 0 <= start < end
                and start < self.last_speech_ms <= end + self.EDGE_TOLERANCE_MS
                and self.covers_restart(result) and 3 <= len(text.split()) <= 12
                # Periods and exclamations frequently end greetings and lead-ins.
                and bool(re.fullmatch(r'[^.?!…]+\w\?', text))
                and not re.search(r'\b(и|или|но|потому|чтобы|если|когда|and|or|but|because|if|when|to)\?$', text, re.I))

    def note_prediction(self, probability):
        self.strongly_incomplete = (
            isinstance(probability, (float, int)) and 0 <= probability < self.LOW_COMPLETION_SCORE
        )

    def invalidate(self):
        if self.future is not None:
            self.future.cancel()
            self.future = None

    def exclude(self):
        self.excluded = True
        self.status = 'superseded' if self.attempted else 'excluded'
        self.invalidate()

    def observe(self, frame):
        if isinstance(frame, InputAudioRawFrame):
            ms = len(frame.audio) * 500 / (frame.sample_rate * frame.num_channels)
            self.audio_ms += ms
            # A correction can exclude the second look while a requested
            # final is still waiting for its continuation window to expire.
            if self.silence is not None:
                self.silence += ms
        if self.excluded:
            return
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self.interim = None
            self.strongly_incomplete = False
            if self.final or self.attempted:
                self.exclude()
            elif self.silence is not None:
                # Silero can split one short phrase before Grok's first final.
                # Restart silence only. Keep the whole utterance in the 8 s bound.
                self.speech_ms += self.silence
                # The start event arrives after Silero confirms speech. Only
                # the onset must fall inside the grace period after VAD stop.
                onset_ms = min(self.MAX_ONSET_MS, max(0, frame.start_secs * 1000))
                if self.silence - onset_ms >= self.MIN_SILENCE_MS or self.speech_ms > 8000:
                    self.exclude()
                    return
                self.resumed_ms = self.audio_ms
                self.silence = None
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            if self.silence is not None:
                self.exclude()
            self.last_speech_ms = self.audio_ms - frame.stop_secs * 1000
            if self.first_pause_ms is None:
                self.first_pause_ms = self.last_speech_ms
            self.silence = 0
        elif isinstance(frame, InputAudioRawFrame):
            if self.silence is None:
                self.speech_ms += ms
                if self.speech_ms > 8000:
                    self.exclude()
        elif isinstance(frame, InterimTranscriptionFrame) and frame.text.strip():
            if self.final:
                self.exclude()
            else:
                self.interim = (frame.text.strip(), frame.result)
        elif isinstance(frame, TranscriptionFrame) and frame.text.strip():
            text = frame.text.strip()
            result = frame.result
            self.word_count = len(text.split())
            if (self.final or not frame.finalized or not isinstance(result, dict)
                    or result.get('fullCoverage') is not True or not 1 <= self.word_count <= 12
                    or not self.covers_restart(result)
                    or not re.search(r'[\w][.?!]$', text)
                    or re.search(r'\b(и|или|но|потому|чтобы|если|когда|and|or|but|because|if|when)[.?!]$', text, re.I)):
                self.exclude()
            self.final = True

    def covers_restart(self, result):
        if self.resumed_ms is None:
            return True
        # A late prefix or a separate tail must never authorize the shorter wait.
        start, end = result.get('audioStartMs'), result.get('audioEndMs')
        return (self.silence is not None and type(start) is int and type(end) is int
                and 0 <= start < self.first_pause_ms and end > self.resumed_ms
                and end >= self.last_speech_ms - self.EDGE_TOLERANCE_MS)

    def report(self):
        self.record(review=self.status, reviewMs=round(self.observed_ms or self.silence or 0))

    def ready(self, analyzer, pending):
        # Poll only from the serialized frame handler. A late worker cannot
        # commit a new utterance, race a VAD restart or delay the fast path.
        if self.excluded or self.silence is None or not self.final:
            return False
        if pending:
            self.exclude()
            return False
        # Grok can punctuate the same greeting with a period or a comma.
        # Internal punctuation should not change when the recheck runs.
        extended = (self.resumed_ms is not None and self.word_count > self.SHORT_PHRASE_WORDS
                    and self.strongly_incomplete)
        if self.silence < (self.EXTENDED_SILENCE_MS if extended else self.MIN_SILENCE_MS):
            return False
        if not self.attempted:
            self.attempted = True
            try:
                self.future = predict_snapshot(analyzer)
            except (AttributeError, RuntimeError, TypeError):
                self.status = 'error'
                return False
            self.future.add_done_callback(lambda f: None if f.cancelled() else f.exception())
            self.status = 'pending'
        if self.future is None or not self.future.done():
            return False
        future, self.future = self.future, None
        try:
            state, _ = future.result()
        except (Exception, asyncio.CancelledError):
            self.status = 'error'
            return False
        if state != EndOfTurnState.COMPLETE:
            self.status = 'incomplete'
            return False
        self.observed_ms = self.silence
        self.status = 'accepted' if self.mode == 'active' else 'shadow'
        self.report()
        return self.mode == 'active'
