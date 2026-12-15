import asyncio
import json
import pytest
from pipecat.frames.frames import (InputAudioRawFrame, InterimTranscriptionFrame,
    TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)
from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from voice_input.early_review import EarlyReview
from voice_input.protocol import parse_command


def final(text='Ты меня слышишь?'):
    return TranscriptionFrame(text, 'user', 'now', finalized=True, result={'fullCoverage':True})


def audio(ms):
    return InputAudioRawFrame(b'\0' * (ms * 32), 16000, 1)


@pytest.mark.parametrize('mode,text,end,allowed', [
    ('active','Ты меня слышишь?',900,True),
    ('shadow','Ты меня слышишь?',900,False),
    ('active','Ты меня слышишь?',500,False),
    ('active','Я хотел уточнить.',900,False),
    ('active','Привет! Ты тут?',900,False),
    ('active','Can you hear me',900,False),
    ('active','Что если я и?',900,False),
])
def test_early_request_needs_a_covered_question(mode,text,end,allowed):
    review=EarlyReview(mode,lambda **kw:None)
    review.observe(VADUserStartedSpeakingFrame())
    review.observe(audio(1100))
    review.observe(InterimTranscriptionFrame(text,'user','now',
        result=dict(fullCoverage=True,audioStartMs=0,audioEndMs=end)))
    review.observe(VADUserStoppedSpeakingFrame(stop_secs=.2))
    review.observe(audio(649))
    assert not review.can_request_final()
    review.observe(audio(1))
    assert review.can_request_final() is allowed
    review.observe(VADUserStartedSpeakingFrame())
    assert not review.can_request_final()


def test_stitched_question_needs_both_sides_of_pause():
    review=EarlyReview('active',lambda **kw:None)
    for ms in (900,400):
        review.observe(VADUserStartedSpeakingFrame())
        review.observe(audio(ms))
        review.observe(VADUserStoppedSpeakingFrame(stop_secs=.2))
        review.observe(audio(349))
    def partial(start):
        return InterimTranscriptionFrame('Hi, can you hear me?','user','now',
            result=dict(fullCoverage=True,audioStartMs=start,audioEndMs=1500))
    review.observe(partial(0))
    assert not review.can_request_final()
    review.observe(audio(1))
    assert review.can_request_final()
    review.observe(partial(1200))
    assert not review.can_request_final()


def test_v3_only():
    msg = dict(type='start',callId='x',sampleRate=24000,keyterms=[],earlyReview='shadow')
    for v in (1,2):
        with pytest.raises(ValueError):
            parse_command(json.dumps(dict(msg,v=v)),v)
    assert parse_command(json.dumps(dict(msg,v=3)),3).earlyReview == 'shadow'


@pytest.mark.parametrize('mode',['active','shadow'])
@pytest.mark.parametrize('text_first',[True,False])
async def test_one_review_after_650_ms(monkeypatch, mode, text_first):
    report = {}
    review = EarlyReview(mode,report.update)
    calls = []
    result = asyncio.get_running_loop().create_future()
    monkeypatch.setattr('voice_input.early_review.predict_snapshot',lambda a:calls.append(a) or result)
    review.observe(VADUserStartedSpeakingFrame())
    if text_first:review.observe(final())
    review.observe(VADUserStoppedSpeakingFrame())
    if not text_first:review.observe(final())
    review.observe(audio(649))
    assert not review.ready('a',False) and calls == []
    review.observe(audio(1))
    assert not review.ready('a',False)
    result.set_result((EndOfTurnState.COMPLETE,None))
    assert review.ready('a',False) == (mode=='active')
    assert report == dict(review='accepted' if mode=='active' else 'shadow',reviewMs=650)
    assert not review.ready('a',False) and calls == ['a']


@pytest.mark.parametrize('change',['sound','fix','interim','pending','reset'])
async def test_reject_stale_positive(monkeypatch, change):
    review = EarlyReview('active',{}.update)
    result = asyncio.get_running_loop().create_future()
    monkeypatch.setattr('voice_input.early_review.predict_snapshot',lambda a:result)
    for frame in [final(),VADUserStoppedSpeakingFrame(),audio(650)]:
        review.observe(frame)
    assert not review.ready(None,False)
    result.set_result((EndOfTurnState.COMPLETE,None))
    if change == 'reset':review.reset()
    if change == 'fix':review.observe(final('Нет, другое.'))
    if change == 'sound':review.observe(VADUserStartedSpeakingFrame())
    if change == 'interim':review.observe(InterimTranscriptionFrame('но','user','now'))
    assert not review.ready(None,change=='pending')
    assert not review.ready(None,False)


async def test_long_speech_incomplete_and_missing_analyzer():
    for frame in [audio(60000),final('Я хотел и.'),final('Пока...')]:
        review = EarlyReview('active',{}.update)
        review.observe(frame)
        assert review.excluded
    review = EarlyReview('active',{}.update)
    for frame in [final(),VADUserStoppedSpeakingFrame(),audio(650)]:
        review.observe(frame)
    assert not review.ready(None,False) and review.status == 'error'


def split_phrase(review, pause=300, start_secs=0):
    for frame in [VADUserStartedSpeakingFrame(), audio(400), VADUserStoppedSpeakingFrame(stop_secs=.2),
                  audio(pause), VADUserStartedSpeakingFrame(start_secs=start_secs), audio(1100),
                  VADUserStoppedSpeakingFrame(stop_secs=.2)]:
        review.observe(frame)


@pytest.mark.parametrize('mode', ['active', 'shadow'])
async def test_one_stitched_final_after_a_short_internal_pause(monkeypatch, mode):
    review = EarlyReview(mode, {}.update)
    review.observe(audio(2000))
    review.reset()  # Grok timestamps are relative to the connection, not the turn
    split_phrase(review)
    frame = final('Привет, как проходит день?')
    frame.result.update(audioStartMs=1900, audioEndMs=3600)
    review.observe(frame)
    result = asyncio.get_running_loop().create_future()
    calls = []
    monkeypatch.setattr('voice_input.early_review.predict_snapshot',lambda a:calls.append(a) or result)
    review.observe(audio(649))
    assert not review.ready('a',False) and not calls
    review.observe(audio(1))
    assert not review.ready('a',False) and calls == ['a']
    result.set_result((EndOfTurnState.COMPLETE,None))
    assert review.ready('a',False) == (mode=='active')
    assert not review.ready('a',False) and calls == ['a']


@pytest.mark.parametrize('pause,start,end', [
    (300,None,None), (300,0,400), (300,0,1200), (300,700,1600), (650,0,1900),
])
def test_no_review_across_uncovered_or_long_pause(pause,start,end):
    review = EarlyReview('active', {}.update)
    split_phrase(review, pause)
    frame = final()
    frame.result.update(audioStartMs=start, audioEndMs=end)
    review.observe(frame)
    assert review.excluded


def test_restart_never_reuses_a_final_or_extends_the_eight_second_window():
    for prefix in ([audio(7600)], [final()]):
        review = EarlyReview('active', {}.update)
        for frame in [*prefix, VADUserStoppedSpeakingFrame(), audio(500), VADUserStartedSpeakingFrame()]:
            review.observe(frame)
        assert review.excluded


@pytest.mark.parametrize('pause,start_secs,end,allowed', [
    (703, .2, 2200, True), (703, .2, 400, False), (703, 0, 2200, False),
    (850, .2, 2350, False), (850, .5, 2350, False),
])
def test_restart_counts_speech_onset_but_coverage_must_reach_last_stop(pause, start_secs, end, allowed):
    review = EarlyReview('active', {}.update)
    split_phrase(review, pause, start_secs)
    frame = final('Я хотел уточнить. В чём разница?')
    frame.result.update(audioStartMs=0, audioEndMs=end)
    review.observe(frame)
    assert (not review.excluded) == allowed
    if allowed:
        assert review.silence == 0
        assert review.speech_ms == 400 + pause + 1100


@pytest.mark.parametrize('score,text,delay', [
    (.02, 'I had a hard day. Can we just talk?', 1350),
    (.02, 'I had a hard day, can we just talk?', 1350),
    (.02, 'Привет, как проходит день?', 650),
    (.02, 'Привет. Как проходит день?', 650),
    (.41, 'Я хотел уточнить. В чём разница между ними?', 650),
    (None, 'I had a hard day. Can we just talk?', 650),
])
async def test_one_review_uses_latest_acoustic_evidence(monkeypatch, score, text, delay):
    review = EarlyReview('active', {}.update)
    calls = []
    done = asyncio.get_running_loop().create_future()
    monkeypatch.setattr('voice_input.early_review.predict_snapshot', lambda a: calls.append(a) or done)
    split_phrase(review)
    review.note_prediction(score)
    frame = final(text)
    frame.result.update(audioStartMs=0, audioEndMs=1800)
    review.observe(frame)
    review.observe(audio(delay - 1))
    assert not review.ready('a', False) and calls == []
    review.observe(audio(1))
    assert not review.ready('a', False) and calls == ['a']
    done.set_result((EndOfTurnState.COMPLETE, None))
    assert review.ready('a', False)
    assert not review.ready('a', False) and calls == ['a']


async def test_negative_recheck_cannot_authorize_or_retry(monkeypatch):
    review = EarlyReview('active', {}.update)
    calls = []
    done = asyncio.get_running_loop().create_future()
    done.set_result((EndOfTurnState.INCOMPLETE, None))
    monkeypatch.setattr('voice_input.early_review.predict_snapshot', lambda a: calls.append(a) or done)
    split_phrase(review, pause=703, start_secs=.2)
    review.note_prediction(.01)
    frame = final('Расскажи мне, как прошёл твой день сегодня?')
    frame.result.update(audioStartMs=0, audioEndMs=2200)
    review.observe(frame)
    review.observe(audio(1350))
    assert not review.ready('a', False) and review.status == 'incomplete'
    review.observe(audio(1500))
    assert not review.ready('a', False) and calls == ['a']


@pytest.mark.parametrize('change', ['interim', 'speech', 'final', 'pending'])
async def test_continuation_during_extended_review_window_aborts(monkeypatch, change):
    review = EarlyReview('active', {}.update)
    monkeypatch.setattr('voice_input.early_review.predict_snapshot', lambda _: pytest.fail('stale inference'))
    split_phrase(review)
    review.note_prediction(.01)
    frame = final('Был очень трудный день. Можем просто поговорить?')
    frame.result.update(audioStartMs=0, audioEndMs=1800)
    review.observe(frame)
    review.observe(audio(1000))
    assert not review.ready(None, False)
    if change == 'speech':
        review.observe(VADUserStartedSpeakingFrame(start_secs=.2))
    if change == 'interim':
        review.observe(InterimTranscriptionFrame('точнее', 'user', 'now'))
    if change == 'final':
        review.observe(final('Точнее, завтра.'))
    review.observe(audio(500))
    assert not review.ready(None, change == 'pending')
    assert not review.ready(None, False)
