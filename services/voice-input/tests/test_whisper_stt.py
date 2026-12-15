import asyncio
import threading

import numpy as np
import pytest
from pipecat.frames.frames import TranscriptionFrame

from voice_input.whisper_stt import WhisperEngine, WhisperMLXSTTService


async def test_local_decode_keeps_automatic_language_and_does_not_translate():
    calls = []

    def decode(audio, **options):
        calls.append((audio, options))
        return {"text": "Проверь WebSocket. Can we switch to English?", "language": "ru"}

    engine = WhisperEngine("/local/model", transcriber=decode)
    try:
        service = WhisperMLXSTTService(engine=engine, terms=["WebSocket", "OpenRouter"])
        frames = [f async for f in service.run_stt(np.array([0, 16384, -32768], dtype="<i2").tobytes())]
        assert len(frames) == 1 and isinstance(frames[0], TranscriptionFrame)
        assert frames[0].text == "Проверь WebSocket. Can we switch to English?"
        assert frames[0].finalized
        audio, options = calls[0]
        np.testing.assert_array_equal(audio, [0, .5, -1])
        assert options["language"] is None and options["task"] == "transcribe"
        assert "WebSocket" in options["initial_prompt"]
    finally:
        engine.close()


async def test_shared_decoder_skips_previews_while_final_is_running():
    started = threading.Event()
    release = threading.Event()
    calls = []

    def decode(audio, **options):
        calls.append(options["initial_prompt"])
        started.set()
        release.wait(2)
        return {"text": "Ready.", "language": "en"}

    engine = WhisperEngine("/local/model", transcriber=decode)
    first = asyncio.create_task(engine.transcribe(b"\0" * 3200, "first"))
    try:
        await asyncio.to_thread(started.wait, 1)
        assert await engine.transcribe(b"\0" * 3200, "preview", preview=True) is None
        second = asyncio.create_task(engine.transcribe(b"\0" * 3200, "second"))
        await asyncio.sleep(.02)
        assert calls == ["first"]
        release.set()
        await asyncio.gather(first, second)
        assert calls == ["first", "second"]
    finally:
        release.set()
        await asyncio.gather(first, return_exceptions=True)
        engine.close()


@pytest.mark.parametrize("fail", [False, True])
async def test_cancel_keeps_decoder_slot_until_native_work_finishes(fail):
    started = threading.Event()
    release = threading.Event()

    def decode(audio, **options):
        started.set()
        release.wait(2)
        if fail:
            raise RuntimeError("Native decoder failed during cancellation")
        return {"text": "Ready.", "language": "en"}

    engine = WhisperEngine("/local/model", transcriber=decode)
    task = asyncio.create_task(engine.transcribe(b"\0" * 3200, ""))
    try:
        await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(.02)
        assert not task.done()
        assert await engine.transcribe(b"\0" * 3200, "", preview=True) is None
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        engine.close()


async def test_project_glossaries_do_not_leak_between_calls(monkeypatch):
    monkeypatch.setenv("WHISPER_INITIAL_PROMPT", "API, pull request")
    prompts = []

    class Engine:
        async def transcribe(self, audio, prompt, **kwargs):
            prompts.append(prompt)
            return {"text": "Done.", "language": "en"}

    for terms in (["ProjectAlpha"], ["ProjectBeta"]):
        service = WhisperMLXSTTService(engine=Engine(), terms=terms)
        _ = [f async for f in service.run_stt(b"\0" * 3200)]
    assert "ProjectAlpha" in prompts[0] and "ProjectBeta" not in prompts[0]
    assert "ProjectBeta" in prompts[1] and "ProjectAlpha" not in prompts[1]
    assert all("pull request" in p for p in prompts)


async def test_timed_out_audio_cannot_appear_as_the_next_user_turn():
    started, release = asyncio.Event(), asyncio.Event()

    class Engine:
        async def transcribe(self, audio, prompt, **kwargs):
            started.set()
            await release.wait()
            return {"text": "Old question.", "language": "en"}

    service = WhisperMLXSTTService(engine=Engine())
    async def collect():return [f async for f in service.run_stt(b"\0" * 3200)]
    task = asyncio.create_task(collect())
    await started.wait()
    service.discard_pending_audio()
    release.set()
    assert await task == []


async def test_preview_is_available_while_speaking_but_dropped_after_segment_ends():
    started, release = asyncio.Event(), asyncio.Event()

    class Engine:
        async def transcribe(self, audio, prompt, **kwargs):
            started.set()
            await release.wait()
            return {"text": "Давай проверим WebSocket.", "language": "ru"}

    service = WhisperMLXSTTService(engine=Engine())
    frames=[]
    async def push(frame):frames.append(frame)
    service.push_frame = push
    service._segment_speaking = True
    task = asyncio.create_task(service._preview(b"\0" * 3200, service._preview_epoch))
    await started.wait()
    service._preview_epoch += 1
    release.set()
    await task
    assert frames == []
    await service._preview(b"\0" * 3200, service._preview_epoch)
    assert len(frames) == 1 and frames[0].text == "Давай проверим WebSocket."


async def test_full_segment_queue_reports_overload_and_discards_the_incomplete_turn():
    service = WhisperMLXSTTService(engine=object(), segment_gap=0)
    service._segment_queue.put_nowait(b"old1")
    service._segment_queue.put_nowait(b"old2")
    service._audio_buffer.extend(b"new audio")
    errors=[]
    async def push_error(message):errors.append(message)
    service.push_error=push_error
    task=asyncio.create_task(service._flush_after_pause(None,service._decode_epoch))
    service._flush_task=task
    await asyncio.wait_for(task,.2)
    assert len(errors)==1
    assert not service._audio_buffer and service._segment_queue.empty()
    assert not service.has_pending_audio()
