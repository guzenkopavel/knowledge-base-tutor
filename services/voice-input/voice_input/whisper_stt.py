"""Local multilingual STT for Apple Silicon; one decoder shared by all calls."""
import asyncio
import os
import platform
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
from loguru import logger
from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"


class WhisperEngine:
    def __init__(self, model_path, *, transcriber):
        self.model_path = model_path
        self.transcriber = transcriber
        self.lock = asyncio.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper-mlx")

    def _decode(self, pcm, prompt):
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        return self.transcriber(
            audio, path_or_hf_repo=self.model_path, language=None, task="transcribe",
            temperature=0, condition_on_previous_text=False,
            initial_prompt=prompt or None, verbose=None,
        )

    async def transcribe(self, pcm, prompt, *, preview=False):
        # A preview never queues behind useful final work from another call.
        if preview and self.lock.locked():
            return None
        async with self.lock:
            future = asyncio.get_running_loop().run_in_executor(self.executor, self._decode, pcm, prompt)
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError as cancelled:
                # Cancelling an asyncio waiter cannot stop an MLX native call.
                # Keep the slot until it really exits; its result is discarded.
                try:
                    await future
                except Exception:
                    pass
                raise cancelled

    def warmup(self):
        self.executor.submit(self._decode, bytes(32000), "").result()

    def close(self):
        self.executor.shutdown(wait=True)


@lru_cache(maxsize=1)
def load_engine():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("whisper-mlx требует Apple Silicon; выберите другой STT_PROVIDER")
    import mlx_whisper
    from huggingface_hub import snapshot_download

    selected = os.environ.get("WHISPER_MLX_MODEL", DEFAULT_MODEL)
    path = Path(selected).expanduser()
    if not path.is_dir():
        try:
            path = Path(snapshot_download(repo_id=selected, local_files_only=True))
        except Exception as exc:
            raise RuntimeError("Нет локальных весов Whisper. Выполните npm run voice:prepare-stt") from exc
    engine = WhisperEngine(str(path), transcriber=mlx_whisper.transcribe)
    try:
        engine.warmup()
    except Exception:
        engine.close()
        raise
    return engine


class WhisperMLXSTTService(SegmentedSTTService):
    def __init__(self, *, terms=(), engine=None, preview_interval=2.0, segment_gap=1.0):
        # Declared pilot budget, not a measured p99 statistic.
        super().__init__(sample_rate=16000,ttfs_p99_latency=float(os.environ.get('VOICE_FINAL_TIMEOUT_MS','6000'))/1000,
                         settings=STTSettings(model=DEFAULT_MODEL, language=None))
        self.engine = engine if engine is not None else load_engine()
        self.prompt = ", ".join(filter(None, [os.environ.get("WHISPER_INITIAL_PROMPT", ""), *terms]))[:1000]
        self.preview_interval = preview_interval
        self._preview_task = None
        self._preview_epoch = 0
        self._decode_epoch = 0
        self._preview_samples = 0
        self._audio_samples = 0
        self._segment_ranges = deque()
        self._segment_speaking = False
        self._pending_segments = 0
        self._segment_queue = asyncio.Queue(maxsize=2)
        self.segment_gap = segment_gap
        self._flush_task = None

    @property
    def wants_wav_segments(self):
        return False

    def has_pending_audio(self):
        return (self._segment_speaking or self._pending_segments > 0
                or bool(self._flush_task and not self._flush_task.done()))

    def discard_pending_audio(self):
        self._decode_epoch += 1
        self._preview_epoch += 1
        self._pending_segments = 0
        self._audio_buffer.clear()
        self._segment_ranges.clear()
        self._segment_speaking = False
        self._user_speaking = False
        if self._flush_task:
            if self._flush_task is not asyncio.current_task():
                self._flush_task.cancel()
            self._flush_task = None
        while not self._segment_queue.empty():
            self._segment_queue.get_nowait()

    async def _handle_user_started_speaking(self, frame):
        continuing = bool(self._flush_task and not self._flush_task.done())
        await self._cancel_flush()
        if not self._segment_speaking:
            self._preview_epoch += 1
            if not continuing:
                self._preview_samples = 0
        self._segment_speaking = True
        await super()._handle_user_started_speaking(frame)

    async def _handle_user_stopped_speaking(self, frame):
        if not self._segment_speaking:
            return
        self._segment_speaking = False
        self._preview_epoch += 1
        # VAD stops within words and clauses too. Keep this audio for a short
        # lookahead so automatic language detection sees the whole phrase.
        self._user_speaking = True
        self._flush_task = self.create_task(self._flush_after_pause(frame, self._decode_epoch))

    async def _flush_after_pause(self, frame, epoch):
        await asyncio.sleep(self.segment_gap)
        if epoch != self._decode_epoch:
            return
        if self._segment_queue.full():
            self.discard_pending_audio()
            await self.push_error("Очередь распознавания заполнена. Повторите реплику.")
            return
        self._pending_segments += 1
        self._segment_ranges.append((max(0,self._audio_samples-len(self._audio_buffer)//2),self._audio_samples))
        await super()._handle_user_stopped_speaking(frame)

    async def _cancel_flush(self):
        if self._flush_task:
            await self.cancel_task(self._flush_task)
            self._flush_task = None

    async def process_audio_frame(self, frame, direction):
        self._audio_samples += len(frame.audio)//2
        await super().process_audio_frame(frame, direction)
        if len(self._audio_buffer) > 16000 * 2 * 120:
            self.discard_pending_audio()
            await self.push_error("Реплика длиннее двух минут. Пожалуйста, разделите её.")
            return
        if not self._segment_speaking:
            return
        self._preview_samples += len(frame.audio) // 2
        if self._preview_samples < self.preview_interval * 16000:
            return
        if self._preview_task and not self._preview_task.done():
            return
        self._preview_samples = 0
        # Jev needs recent speech, not repeated decoding of a long monologue.
        audio = bytes(self._audio_buffer[-16000 * 2 * 8:])
        full=len(audio)==len(self._audio_buffer)
        span=(max(0,self._audio_samples-len(audio)//2),self._audio_samples)
        self._preview_task = self.create_task(self._preview(audio, self._preview_epoch,span,full))

    async def _preview(self, audio, epoch,span=None,full=False):
        span=span or (max(0,self._audio_samples-len(audio)//2),self._audio_samples)
        try:
            result = await self.engine.transcribe(audio, self.prompt, preview=True)
            if epoch != self._preview_epoch or not self._segment_speaking or result is None:
                return
            text = result.get("text", "").strip()
            if text:
                await self.push_frame(InterimTranscriptionFrame(text, "user", time_now_iso8601(),
                    result={"audioStartMs":round(span[0]/16),"audioEndMs":round(span[1]/16),"fullCoverage":full}))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Whisper preview failed: {}", type(exc).__name__)

    async def run_stt(self, audio):
        epoch = self._decode_epoch
        span = self._segment_ranges.popleft() if self._segment_ranges else None
        try:
            result = await self.engine.transcribe(audio, self.prompt)
        finally:
            # Clear before yielding: the turn strategy checks this when it sees
            # the final frame. A later queued segment still keeps the barrier up.
            if epoch == self._decode_epoch:
                self._pending_segments = max(0, self._pending_segments - 1)
        if epoch != self._decode_epoch:
            return
        text = result.get("text", "").strip()
        if text:
            try:
                language = Language(result.get("language"))
            except (ValueError, TypeError):
                language = None
            yield TranscriptionFrame(text, "user", time_now_iso8601(), language=language, finalized=True,
                result={"audioStartMs":round(span[0]/16),"audioEndMs":round(span[1]/16),"fullCoverage":True} if span else None)

    async def _cancel_preview(self):
        self._preview_epoch += 1
        if self._preview_task:
            await self.cancel_task(self._preview_task)
            self._preview_task = None

    async def cancel(self, frame):
        await self._cancel_flush()
        await self._cancel_preview()
        await super().cancel(frame)

    async def stop(self, frame):
        await self._cancel_flush()
        await self._cancel_preview()
        await super().stop(frame)
