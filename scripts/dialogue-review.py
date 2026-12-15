"""Offline Smart Turn control. --replay uses real VAD and the raw-02 final delay."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import time
import wave
from collections import Counter

from voice_input.runtime import create_analyzers, PcmResampler
from voice_input.early_review import EarlyReview
from pipecat.frames.frames import (InputAudioRawFrame, TranscriptionFrame,
    VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)
from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState

folder = Path(__file__).resolve().parents[1] / 'output/playwright/dialogue'


def read_pcm(item):
    with wave.open(str(folder / (item['id'] + '.wav')), 'rb') as wav:
        pcm = wav.readframes(wav.getnframes())
    assert hashlib.sha256(pcm).hexdigest() == item['sha256']
    return pcm


async def replay(item, mode, lead_ms):
    from pipecat.processors.frame_processor import FrameProcessor
    from voice_input.pipeline import VoicePipeline

    class LocalSTT(FrameProcessor):
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            await self.push_frame(frame, direction)

    end_ms = lead_ms + round(item['endSample'] / 24)
    pcm = bytes(48 * lead_ms) + read_pcm(item) + bytes(48 * 4000)
    stops, endpoints = [], []

    async def emit(event):
        if event['type'] == 'vad' and event['phase'] == 'stop':
            stops.append(pipeline.audio_ms)
        if event['type'] == 'endpoint':
            assert event['text'] == item['words']
            endpoints.append(pipeline.audio_ms)
        assert event['type'] not in ('error', 'empty_turn')

    pipeline = VoicePipeline('', [], emit, stt_factory=LocalSTT, stt_provider='grok', early_review=mode)
    final_ms = None
    try:
        await pipeline.start()
        start = time.monotonic()
        for i in range(0, len(pcm), 960):
            await pipeline.feed(pcm[i:i+960])
            if (final_ms is None and stops and stops[-1] >= end_ms
                    and pipeline.audio_ms - stops[-1] >= 910):
                final_ms = pipeline.audio_ms
                await pipeline.task.queue_frame(TranscriptionFrame(
                    item['words'], 'u', 't', finalized=True,
                    result=dict(audioStartMs=lead_ms, audioEndMs=end_ms, fullCoverage=True)))
            await asyncio.sleep(max(0, start + (i + 960) / 48000 - time.monotonic()))
        assert final_ms is not None and len(endpoints) == 1 and endpoints[0] >= final_ms
        print(item['id'], mode, 'lead', lead_ms, 'stops', len(stops),
              'final-to-endpoint ms', endpoints[0] - final_ms, pipeline.review_result)
    finally:
        await pipeline.close()


async def check(item, smart):
    pcm = read_pcm(item)
    resampler = PcmResampler(24000)
    audio = b''.join(resampler.feed(pcm[i:i+4800], last=i+4800 >= len(pcm))
                     for i in range(0,len(pcm),4800))
    smart.clear()
    review = EarlyReview('shadow', {}.update)
    review.observe(VADUserStartedSpeakingFrame())
    for i in range(0, len(audio), 640):
        chunk = audio[i:i+640]
        smart.append_audio(chunk, True)
        review.observe(InputAudioRawFrame(chunk, 16000, 1))
    review.observe(TranscriptionFrame(item['words'], 'u', 't', finalized=True, result={'fullCoverage':True}))
    review.observe(VADUserStoppedSpeakingFrame())
    state, _ = await smart.analyze_end_of_turn()
    if state == EndOfTurnState.COMPLETE:
        return 'ordinary'
    for _ in range(33):
        smart.append_audio(bytes(640), False)
        review.observe(InputAudioRawFrame(bytes(640), 16000, 1))
    assert not review.ready(smart, False)
    if review.future is not None:
        await review.future
        assert not review.ready(smart, False)
    assert review.status in ('incomplete','shadow','excluded')
    return review.status


async def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', action='store_true')
    controls = json.loads((folder / 'controls.json').read_text())
    assert len(controls) == 24
    if parser.parse_args().replay:
        sample = next(item for item in controls if item['id'] == '1-1')
        for lead in (500, 1500, 4740):
            await asyncio.gather(*(replay(sample, mode, lead) for mode in ('off','active')))
        return
    _, smart = create_analyzers()
    smart.set_sample_rate(16000)
    try:
        start = time.process_time()
        counts = Counter()
        for item in controls:
            status = await check(item, smart)
            print(item['id'], status)
            counts[status] += 1
        print(dict(counts), 'CPU seconds', round(time.process_time()-start, 3))
    finally:
        await smart.cleanup()


asyncio.run(run())
