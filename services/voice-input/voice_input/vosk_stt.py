"""Offline Russian streaming STT, with a decoder per call and shared weights."""
import asyncio
import json
import os
from functools import lru_cache
from pathlib import Path

from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import STTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601
from vosk import KaldiRecognizer, Model


@lru_cache(maxsize=1)
def load_model():
    default = Path.home() / ".cache/voice-input/vosk-model-small-ru-0.22"
    path = Path(os.environ.get("VOSK_MODEL_PATH", default)).expanduser()
    if not (path / "am/final.mdl").is_file():
        raise RuntimeError(f"Установите русскую модель Vosk в {path}")
    return Model(str(path))


class VoskSTTService(STTService):
    def __init__(self):
        super().__init__(sample_rate=16000, settings=STTSettings(model="vosk", language=Language.RU))
        self.recognizer = KaldiRecognizer(load_model(), 16000)
        self.previous_partial = ""

    async def run_stt(self, audio):
        final = await asyncio.to_thread(self.recognizer.AcceptWaveform, audio)
        if final:
            text = json.loads(self.recognizer.Result())["text"]
            self.previous_partial = ""
        else:
            text = json.loads(self.recognizer.PartialResult())["partial"]
            if text == self.previous_partial:
                return
            self.previous_partial = text
        if text:
            args = (text, "user", time_now_iso8601())
            if final:
                yield TranscriptionFrame(*args, language=Language.RU, finalized=True)
            else:
                yield InterimTranscriptionFrame(*args, language=Language.RU)
