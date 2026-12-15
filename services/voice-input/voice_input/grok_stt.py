"""Direct xAI streaming ASR. Smart Turn still owns the conversational endpoint."""
import asyncio
import json
import math
import os
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame, ErrorFrame
from pipecat.services.stt_service import STTService
from pipecat.services.settings import STTSettings
from pipecat.utils.time import time_now_iso8601
from .diarization import combine_evidence, finite, speaker_evidence
from .limits import checked_text, UtteranceTooLong, INPUT_TOO_LONG

DEFAULT_MODEL = 'grok-voice-transcribe-2.0'
DEFAULT_ENDPOINTING_MS = 400


def endpointing_ms(*, diarize=False):
    """Only tune the ASR segment boundary. Smart Turn still owns the user turn."""
    value = os.environ.get('GROK_STT_ENDPOINTING_MS', str(DEFAULT_ENDPOINTING_MS))
    if value not in ('200', str(DEFAULT_ENDPOINTING_MS)):
        raise ValueError('GROK_STT_ENDPOINTING_MS должен быть 200 или 400')
    # Speaker evidence needs the original segmentation until tested separately.
    return DEFAULT_ENDPOINTING_MS if diarize else int(value)


def audio_range(event):
    start, duration = event.get('start'), event.get('duration')
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
           for v in (start, duration)):
        raise ValueError('Invalid Grok audio range')
    return round(start * 1000), round((start + duration) * 1000)


class GrokTranscriptAssembler:
    """Chunk finals lock a prefix; speech_final repeats the stitched utterance.

    Only speech_final becomes an append-only TranscriptionFrame. Range-based
    replacement also handles providers emitting a cumulative interim instead
    of just the tail, without removing legitimate repeated spoken words.
    """
    def __init__(self, *, diarize=False):
        self.diarize = diarize
        self.chunks = []
        self.committed_end = -1
        self.last = None
        self.discarded_through_ms = -1

    def discard(self, through_ms):
        self.chunks.clear()
        self.last = None
        self.discarded_through_ms = through_ms

    def frame(self, event):
        start, end = audio_range(event)
        final = event.get('is_final') is True and event.get('speech_final') is True
        if end <= max(self.committed_end, self.discarded_through_ms):
            return None
        text = event.get('text')
        if not isinstance(text, str):
            raise ValueError('Invalid Grok text')
        text = text.strip()
        if start < self.discarded_through_ms:
            # A stitched result can straddle the timeout. Rebuild only the
            # part attributable to new audio. Interims may omit word times.
            words = event.get('words')
            if not isinstance(words, list) or not 0 < len(words) <= 512:
                return None
            fresh = [
                word for word in words if isinstance(word, dict)
                and finite(word.get('start')) and round(word['start'] * 1000) >= self.discarded_through_ms
                and isinstance(word.get('text'), str) and word['text'].strip()
            ]
            if not fresh:
                return None
            start = round(min(word['start'] for word in fresh) * 1000)
            text = ' '.join(word['text'].strip() for word in fresh)
            event = {**event, 'words': fresh, 'text': text}
        prefix = [c for c in self.chunks if c[1] <= start and c[2].strip()]
        complete = ' '.join([*(c[2] for c in prefix), text]).strip()
        evidence = combine_evidence([*(c[3] for c in prefix), *([speaker_evidence(event)] if text else [])]) if self.diarize else None
        checked_text(complete)
        first = prefix[0][0] if prefix else start
        if final:
            self.chunks.clear()
            self.committed_end = end
        elif event.get('is_final') is True:
            self.chunks = [*prefix, *([(start, end, text, speaker_evidence(event) if self.diarize else None)] if text else [])]
        signature = (first, end, complete, final, json.dumps(evidence,sort_keys=True))
        if not complete or signature == self.last:
            return None
        self.last = signature
        cls = TranscriptionFrame if final else InterimTranscriptionFrame
        return cls(complete, 'user', time_now_iso8601(), language=None,
                   result=dict(audioStartMs=first, audioEndMs=end, fullCoverage=True,
                               **({'speakerEvidence':evidence} if self.diarize else {})),
                   **({'finalized': True} if final else {}))


class GrokSTTService(STTService):
    READY_TIMEOUT_SECONDS = 6
    WRITE_TIMEOUT_SECONDS = 3

    def __init__(self, *, api_key, model=DEFAULT_MODEL, terms=(), diarize=False):
        super().__init__(sample_rate=16000,
            ttfs_p99_latency=float(os.environ.get('VOICE_FINAL_TIMEOUT_MS', '6000')) / 1000,
            settings=STTSettings(model=model, language=None))
        if not api_key:
            raise ValueError('Grok STT: нужен XAI_API_KEY')
        if model != DEFAULT_MODEL or len(terms) > 50 or any(not t.strip() or len(t) > 50 for t in terms):
            raise ValueError('Grok STT: проверьте модель и термины (до 50 символов)')
        self._key = api_key
        self._terms = list(terms)
        self._socket = self._reader = None
        self._closing = self._failed = False
        self._write_lock = asyncio.Lock()
        self._diarize = diarize
        self._endpointing_ms = endpointing_ms(diarize=diarize)
        self._assembler = GrokTranscriptAssembler(diarize=diarize)
        self._audio_samples = 0
        self._awaiting_from_ms = None

    async def setup(self, setup):
        await super().setup(setup)
        params = dict(model=self._settings.model, sample_rate=16000, encoding='pcm',
                      interim_results='true', endpointing=self._endpointing_ms, filler_words='true')
        if self._diarize:
            params['diarize'] = 'true'
        # No language lock, no cloud Smart Turn, no key in URL.
        query = urlencode([*params.items(), *(('keyterm', term) for term in self._terms)])
        try:
            async with asyncio.timeout(self.READY_TIMEOUT_SECONDS):
                self._socket = await connect('wss://api.x.ai/v1/stt?' + query,
                    additional_headers={'Authorization': 'Bearer ' + self._key},
                    open_timeout=self.READY_TIMEOUT_SECONDS, close_timeout=1,
                    # Provider messages can include word timings in addition to the full text.
                    max_size=4_194_304, max_queue=16)
                event = json.loads(await self._socket.recv())
                if event.get('type') != 'transcript.created':
                    raise ValueError('Grok not ready')
            self._reader = self.create_task(self._receive())
        except asyncio.CancelledError:
            await self._disconnect()
            raise
        except Exception:
            await self._disconnect()
            # Provider errors/handshake URLs may include secrets or metadata.
            raise RuntimeError('Grok STT: не удалось подключиться. Проверьте ключ xAI, баланс и сеть.') from None

    def has_pending_audio(self):
        return self._awaiting_from_ms is not None and not self._failed

    def discard_pending_audio(self):
        self._awaiting_from_ms = None
        self._assembler.discard(self._audio_samples / 16)

    async def finalize_pending_audio(self):
        if self.has_pending_audio():
            await self._send(json.dumps({'type': 'finalize'}))

    async def _receive(self):
        try:
            async for raw in self._socket:
                if self._closing:
                    return
                event = json.loads(raw)
                if event.get('type') == 'transcript.partial':
                    start, end = audio_range(event)
                    frame = self._assembler.frame(event)
                    if event.get('is_final') is True and event.get('speech_final') is True:
                        # A late final from the previous acoustic burst must not
                        # release the pending continuation after its VAD start.
                        fresh = frame is not None or (
                            not event.get('text', '').strip() and start >= self._assembler.discarded_through_ms
                        )
                        if fresh and self._awaiting_from_ms is not None and end > self._awaiting_from_ms:
                            self._awaiting_from_ms = None
                    elif frame and self._awaiting_from_ms is None:
                        self._awaiting_from_ms = start
                    if frame:
                        await self.push_frame(frame)
                elif event.get('type') in ('error', 'transcript.done'):
                    # audio.done is deliberately not used at acoustic pauses:
                    # it terminates the whole stream and repeats call history.
                    await self._error()
                    return
            await self._error()
        except asyncio.CancelledError:
            raise
        except UtteranceTooLong:
            await self._error(INPUT_TOO_LONG)
        except Exception:
            await self._error()

    async def _error(self, message=None):
        if self._closing or self._failed:
            return
        self._failed = True
        await self.push_frame(ErrorFrame(error=message or 'Grok STT недоступен. Повторите звонок.'))
        if self._socket:
            await self._socket.close()

    async def _send(self, message):
        async with self._write_lock:
            if self._closing or self._failed or not self._socket:
                return False
            try:
                await asyncio.wait_for(self._socket.send(message), self.WRITE_TIMEOUT_SECONDS)
                return True
            except asyncio.CancelledError:
                raise
            except Exception:
                await self._error()
                return False

    async def run_stt(self, audio):
        if await self._send(audio):
            self._audio_samples += len(audio) // 2
        yield None

    async def _handle_vad_user_started_speaking(self, frame):
        self._awaiting_from_ms = max(0, self._audio_samples / 16 - frame.start_secs * 1000)
        await super()._handle_vad_user_started_speaking(frame)

    async def _disconnect(self):
        self._closing = True
        reader, self._reader = self._reader, None
        if reader:
            await self.cancel_task(reader)
        socket, self._socket = self._socket, None
        if socket:
            await socket.close()
        self._awaiting_from_ms = None

    async def cancel(self, frame):
        await self._disconnect()
        await super().cancel(frame)

    async def stop(self, frame):
        await self._disconnect()
        await super().stop(frame)

    async def cleanup(self):
        await self._disconnect()
        await super().cleanup()
