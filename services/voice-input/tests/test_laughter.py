from types import SimpleNamespace
from unittest.mock import AsyncMock
import numpy as np
from voice_input.laughter import is_laughter
from voice_input.pipeline import VoicePipeline
from voice_input.protocol import VoiceEnvelope, parse_command


class ClassScores:
    def __init__(self, scores):
        self.scores = scores

    def run(self, names, inputs):
        assert names == ['output_0'] and inputs['waveform'].dtype == np.float32
        result = np.zeros((2, 521))
        for index, value in self.scores.items():
            result[:, index] = value
        return [result]


def test_acoustic_evidence_rejects_silence_cry_and_cough():
    pcm = np.full(12000, 2000, dtype='<i2').tobytes()
    for scores, expected in [({13:.7}, True), ({13:.7,19:.4}, False), ({13:.6,42:.9}, False)]:
        assert is_laughter(ClassScores(scores), pcm) is expected
    assert not is_laughter(None, bytes(len(pcm)))


async def test_standalone_laugh_without_vad_emits_once_and_mute_clears_buffer():
    events = []
    async def emit(event):
        events.append(event)
    pipeline = VoicePipeline('', [], emit)
    pipeline.aggregator = SimpleNamespace(reset=AsyncMock())
    pipeline.laughter_model = ClassScores({13:.8})
    for i in range(60):
        pcm = np.full(320, 4000 if i < 30 else 0, dtype='<i2').tobytes()
        pipeline.audio_samples += 480
        pipeline.recent_pcm.extend(pcm)
        await pipeline.detect_unvoiced_laugh(pcm)
    assert events == [{'type':'empty_turn','utteranceId':1,'acousticCue':'laughter','cueStartMs':0}]
    pipeline.aggregator.reset.assert_awaited_once()
    await pipeline.mute(True)
    assert not pipeline.recent_pcm


def test_worker_opt_in_and_old_endpoint_contract():
    cmd = '{"v":1,"type":"start","callId":"id","keyterms":[],"sampleRate":24000}'
    assert not parse_command(cmd).acousticCues
    event={'v':1,'type':'empty_turn','callId':'id','seq':1,'audioMs':20,'utteranceId':1}
    encoded=VoiceEnvelope.validate_python(event).model_dump(exclude_unset=True)
    assert encoded == event


async def test_live_cue_is_opt_in_activity_without_endpoint_or_duplicate():
    events = []
    async def emit(event):
        events.append(event)
    p = VoicePipeline('', [], emit, live_laughter=True)
    p.laughter_model = ClassScores({13:.8})
    p.ensure_id()
    p.recent_pcm.extend(np.full(24000, 3000, dtype='<i2').tobytes())
    p.audio_samples, p.last_vad_ms, p.vad_active = 48000, 1800, True
    await p.detect_live_laugh()
    p.audio_samples += 24000
    await p.detect_live_laugh()
    assert p.pending
    assert events == [{'type':'vad','phase':'activity','utteranceId':1,'acousticCue':'laughter'}]
