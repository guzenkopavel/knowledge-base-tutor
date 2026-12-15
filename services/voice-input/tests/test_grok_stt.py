import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from websockets.asyncio.client import connect as real_connect
from websockets.asyncio.server import serve
from pipecat.frames.frames import (InputAudioRawFrame, InterimTranscriptionFrame,
    TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)
from voice_input import grok_stt
from voice_input.grok_stt import GrokSTTService, GrokTranscriptAssembler
from voice_input.pipeline import VoicePipeline, normalize_transcript
from test_pipeline import CompleteTurn, deterministic_analyzers


def result(text, start, duration, *, final=False, speech_final=False):
    return dict(type='transcript.partial', text=text, start=start, duration=duration,
                is_final=final, speech_final=speech_final)


def test_chunk_finals_and_stitched_final_do_not_repeat_words():
    assembler = GrokTranscriptAssembler()
    a = assembler.frame(result('Проверь', 0, 1, final=True))
    assert isinstance(a, InterimTranscriptionFrame)
    assert assembler.frame(result('Проверь', 0, 1, final=True)) is None
    b = assembler.frame(result('WebSocket', 1, 1))
    assert b.text == 'Проверь WebSocket'
    final = assembler.frame(result('Проверь WebSocket.', 0, 2, final=True, speech_final=True))
    assert isinstance(final, TranscriptionFrame)
    assert final.text == 'Проверь WebSocket.'
    assert normalize_transcript(final, 1, 2000)['endMs'] == 4000
    assert assembler.frame(result('Проверь WebSocket.', 0, 2, final=True, speech_final=True)) is None
    # Repeating the same words later is legitimate speech, not a duplicate event.
    again = assembler.frame(result('Проверь WebSocket.', 3, 2, final=True, speech_final=True))
    assert again.text == final.text


def test_cumulative_interim_replaces_overlapping_chunk_and_discard_drops_late_text():
    assembler = GrokTranscriptAssembler()
    assembler.frame(result('I need', 0, 1, final=True))
    assert assembler.frame(result('I need the API key', 0, 2)).text == 'I need the API key'
    assembler.discard(2000)
    assert assembler.frame(result('Теперь новый вопрос', 3, 1)).text == 'Теперь новый вопрос'
    assert assembler.frame(result('I need the API key.', 0, 2, final=True, speech_final=True)) is None
    assert assembler.frame(result('Теперь новый вопрос.', 3, 2, final=True, speech_final=True)).text == 'Теперь новый вопрос.'


def test_stitched_final_after_discard_keeps_only_words_from_fresh_audio():
    assembler = GrokTranscriptAssembler()
    assembler.discard(2000)
    event = result('Старое. Новый вопрос?', 0, 4, final=True, speech_final=True)
    event['words'] = [
        dict(text='Старое.', start=.5, end=1.5),
        dict(text='Новый', start=2.5, end=2.9),
        dict(text='вопрос?', start=3.0, end=3.5),
    ]
    frame = assembler.frame(event)
    assert frame.text == 'Новый вопрос?'
    assert frame.result['audioStartMs'] == 2500


async def local_server(monkeypatch, handler):
    server = await serve(handler, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    def connect(url, **kwargs):
        return real_connect(f'ws://127.0.0.1:{port}/v1/stt?{urlsplit(url).query}', **kwargs)
    monkeypatch.setattr(grok_stt, 'connect', connect)
    return server


async def wait_for(predicate, seconds=2):
    async with asyncio.timeout(seconds):
        while not predicate():
            await asyncio.sleep(.01)


async def test_requests_missing_final_only_after_smart_turn_accepts_the_pause(monkeypatch):
    from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
    from voice_input.turn_stop import StableTranscriptTurnStopStrategy

    requests, events = [], []
    second_burst = False

    async def recognize(ws):
        nonlocal second_burst
        await ws.send(json.dumps(dict(type='transcript.created')))
        async for message in ws:
            if isinstance(message, bytes):
                second_burst = second_burst or len(requests) > 0
                requests.append(message)
                await ws.send(json.dumps(result('Проверь API' if second_burst else 'Проверь', 0,
                                                .8 if second_burst else .4)))
            else:
                requests.append(json.loads(message))
                await ws.send(json.dumps(result('Проверь API.', 0, .8, final=True, speech_final=True)))

    class PausedThought(CompleteTurn):
        stops = 0

        async def analyze_end_of_turn(self):
            self.stops += 1
            return (EndOfTurnState.INCOMPLETE if self.stops == 1 else EndOfTurnState.COMPLETE), None

    def analyzers():
        vad, _ = deterministic_analyzers()
        return vad, PausedThought(sample_rate=16000)

    async def emit(event):
        events.append(event)

    monkeypatch.setattr(StableTranscriptTurnStopStrategy, 'FINALIZE_DELAY_SECONDS', .1, raising=False)
    server = await local_server(monkeypatch, recognize)
    p = VoicePipeline('key', [], emit, stt_factory=lambda: GrokSTTService(api_key='key'),
                      analyzers_factory=analyzers)
    try:
        await p.start()
        for i in range(2):
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await p.task.queue_frame(InputAudioRawFrame(b'\1\0' * 6400, 16000, 1))
            await wait_for(lambda: sum(e['type'] == 'transcript' and not e['stable'] for e in events) == i + 1)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame())
            if i == 0:
                await asyncio.sleep(.2)
                assert len(requests) == 1
                assert not [e for e in events if e['type'] == 'endpoint']
        await wait_for(lambda: any(e['type'] == 'endpoint' for e in events))
        assert [e['text'] for e in events if e['type'] == 'endpoint'] == ['Проверь API.']
        assert [r for r in requests if isinstance(r, dict)] == [{'type': 'finalize'}]
    finally:
        await p.close()
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize('resume',[False,True])
async def test_fast_finalize_never_submits_interim_or_discards_continuation(monkeypatch,resume):
    monkeypatch.setenv('GROK_STT_FAST_FINALIZE','1')
    events,requests=[],[]
    async def emit(event):
        events.append(event)
    async def recognize(ws):
        await ws.send(json.dumps(dict(type='transcript.created')))
        async for message in ws:
            if isinstance(message,bytes):
                if message[0]==1:
                    await ws.send(json.dumps(result('Как у тебя дела?',0,1.6)))
                if message[0]==2:
                    await ws.send(json.dumps(result('Сегодня.',2,.5,final=True,speech_final=True)))
                continue
            requests.append(json.loads(message))
            await ws.send(json.dumps(result('Как у тебя дела?',0,1.6,final=True,speech_final=True)))
    server=await local_server(monkeypatch,recognize)
    p=VoicePipeline('key',[],emit,stt_provider='grok',early_review='active',
        stt_factory=lambda:GrokSTTService(api_key='key'),analyzers_factory=deterministic_analyzers)
    async def pcm(ms,value=0):
        await p.task.queue_frame(InputAudioRawFrame(bytes([value,0])*(16*ms),16000,1))
    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await pcm(800)
        await p.task.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=.2))
        await pcm(200)
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await pcm(600,1)
        await wait_for(lambda:any(e['type']=='transcript' for e in events))
        await p.task.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=.2))
        await pcm(360)
        await wait_for(lambda:any(e.get('stable') for e in events),1)
        assert requests==[{'type':'finalize'}]
        assert not any(e['type']=='endpoint' for e in events)
        if resume:
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await pcm(600,2)
            await wait_for(lambda:sum(bool(e.get('stable')) for e in events)==2)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=.2))
        await pcm(320)
        await wait_for(lambda:any(e['type']=='endpoint' for e in events))
        assert [e['text'] for e in events if e['type']=='endpoint']==[
            'Как у тебя дела? Сегодня.' if resume else 'Как у тебя дела?']
        assert len(requests)==1
    finally:
        await p.close()
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize("configured,diarize,expected", [
    (None, False, "400"),
    ("200", False, "200"),
    ("200", True, "400"),
])
async def test_real_ws_waits_for_ready_and_keeps_one_thought_across_asr_segments(
        monkeypatch, configured, diarize, expected):
    if configured is None:
        monkeypatch.delenv('GROK_STT_ENDPOINTING_MS', raising=False)
    else:
        monkeypatch.setenv('GROK_STT_ENDPOINTING_MS', configured)
    allow_ready = asyncio.Event()
    connected = asyncio.Event()
    requests, auth, queries, events = [], [], [], []
    async def recognize(ws):
        auth.append(ws.request.headers.get('Authorization'))
        queries.append(parse_qs(urlsplit(ws.request.path).query))
        connected.set()
        await allow_ready.wait()
        await ws.send(json.dumps(dict(type='transcript.created')))
        segment = 0
        async for message in ws:
            requests.append(message)
            if isinstance(message, bytes):
                text = ['Проверь', 'WebSocket и OpenRouter.'][segment]
                await ws.send(json.dumps(result(text, segment * .4, .4, final=True)))
                # Provider endpointing finalizes its segment independently;
                # the local acoustic stop must not force a premature flush.
                await asyncio.sleep(.08)
                event = result(text, segment * .4, .4, final=True, speech_final=True)
                event['words']=[dict(text=w,start=segment*.4,end=(segment+1)*.4,speaker=0,speaker_confidence=.95) for w in text.split()]
                await ws.send(json.dumps(event))
                await ws.send(json.dumps(event))
                segment += 1
    server = await local_server(monkeypatch, recognize)
    class PausedThought(CompleteTurn):
        stops = 0
        async def analyze_end_of_turn(self):
            from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
            self.stops += 1
            return (EndOfTurnState.INCOMPLETE if self.stops == 1 else EndOfTurnState.COMPLETE), None
    def analyzers():
        vad, _ = deterministic_analyzers()
        return vad, PausedThought(sample_rate=16000)
    async def emit(event): events.append(event)
    p = VoicePipeline('private-key', ['WebSocket', 'OpenRouter'], emit,
        stt_provider='grok', analyzers_factory=analyzers, diarization=diarize)
    start = asyncio.create_task(p.start())
    try:
        await asyncio.wait_for(connected.wait(), 2)
        await asyncio.sleep(.03)
        assert not start.done() and requests == []
        allow_ready.set()
        await start
        for i in range(2):
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            pcm = b'\1\0' * 6400
            await p.task.queue_frame(InputAudioRawFrame(pcm, 16000, 1))
            await wait_for(lambda: len([r for r in requests if isinstance(r, bytes)]) == i + 1)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame())
            await wait_for(lambda: len([e for e in events if e['type'] == 'transcript' and e['stable']]) == i + 1)
            if not i:
                await asyncio.sleep(.1)
                assert not [e for e in events if e['type'] == 'endpoint']
        await wait_for(lambda: any(e['type'] == 'endpoint' for e in events))
        assert [e['text'] for e in events if e['type'] == 'endpoint'] == ['Проверь WebSocket и OpenRouter.']
        endpoint=next(e for e in events if e['type']=='endpoint')
        if diarize:
            assert endpoint['speakerEvidence']['speakers']==[0]
            assert endpoint['speakerEvidence']['complete'] and endpoint['speakerEvidence']['inputEpoch']==1
        else:
            assert 'speakerEvidence' not in endpoint
        assert auth == ['Bearer private-key']
        assert queries[0]['sample_rate'] == ['16000']
        assert queries[0]['interim_results'] == ['true']
        assert queries[0].get('diarize') == (['true'] if diarize else None)
        assert queries[0]['endpointing'] == [expected]
        assert queries[0]['keyterm'] == ['WebSocket', 'OpenRouter']
        assert 'language' not in queries[0] and 'smart_turn' not in queries[0]
        assert all(r == pcm for r in requests if isinstance(r, bytes))
        assert all(isinstance(r, bytes) for r in requests)
        assert 'private-key' not in str(events)
    finally:
        allow_ready.set()
        await start
        await p.close()
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize('bad', ['0', '100', 'bad-value'])
def test_unknown_endpointing_fails_before_connect(monkeypatch, bad):
    monkeypatch.setenv('GROK_STT_ENDPOINTING_MS', bad)
    with pytest.raises(ValueError, match='GROK_STT_ENDPOINTING_MS'):
        GrokSTTService(api_key='private-key')


async def test_missing_ready_is_bounded_and_provider_error_is_sanitized(monkeypatch):
    async def recognize(ws):
        await ws.send(json.dumps(dict(type='error', message='secret-from-provider')))
        await ws.wait_closed()
    server = await local_server(monkeypatch, recognize)
    async def emit(event): pass
    p = VoicePipeline('key', [], emit, stt_factory=lambda: GrokSTTService(api_key='key'),
                      analyzers_factory=deterministic_analyzers)
    try:
        with pytest.raises(RuntimeError, match='STT') as error:
            await p.start()
        assert 'secret-from-provider' not in str(error.value)
    finally:
        await p.close()
        server.close()
        await server.wait_closed()


async def test_error_after_ready_closes_stream_without_exposing_provider_details(monkeypatch):
    closed = asyncio.Event()
    async def recognize(ws):
        try:
            await ws.send(json.dumps(dict(type='transcript.created')))
            await ws.recv()
            await ws.send(json.dumps(dict(type='error', message='secret-from-provider')))
            await ws.wait_closed()
        finally: closed.set()
    server = await local_server(monkeypatch, recognize)
    events = []
    async def emit(event): events.append(event)
    p = VoicePipeline('private-key', [], emit, stt_factory=lambda: GrokSTTService(api_key='private-key'),
                      analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.task.queue_frame(InputAudioRawFrame(b'\0' * 640, 16000, 1))
        await wait_for(lambda: any(e['type'] == 'error' for e in events))
        await asyncio.wait_for(closed.wait(), 2)
        assert 'secret-from-provider' not in str(events) and 'private-key' not in str(events)
        assert len([e for e in events if e['type'] == 'error']) == 1
    finally:
        await p.close()
        server.close()
        await server.wait_closed()


async def test_mute_closes_old_stream_and_unmute_uses_fresh_recognizer(monkeypatch):
    sessions = []
    async def recognize(ws):
        sessions.append(ws)
        await ws.send(json.dumps(dict(type='transcript.created')))
        await ws.wait_closed()
    server = await local_server(monkeypatch, recognize)
    events = []
    async def emit(event): events.append(event)
    p = VoicePipeline('key', [], emit, stt_factory=lambda: GrokSTTService(api_key='key'),
                      analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.mute(True)
        assert sessions[0].close_code is not None
        before = len(events)
        await p.feed(b'\0' * 960)
        assert len(events) == before
        await p.mute(False)
        assert len(sessions) == 2
        await p.close()
        assert sessions[1].close_code is not None
        assert not [e for e in events if e['type'] in ('transcript', 'endpoint')]
    finally:
        await p.close()
        server.close()
        await server.wait_closed()


async def test_late_previous_final_cannot_release_an_unrecognized_continuation(monkeypatch):
    release_tail = asyncio.Event()
    old_final = asyncio.Event()
    async def recognize(ws):
        await ws.send(json.dumps(dict(type='transcript.created')))
        await ws.recv()
        await ws.send(json.dumps(result('Проверь', 0, .4)))
        await ws.recv()
        await ws.send(json.dumps(result('Проверь', 0, .4, final=True, speech_final=True)))
        old_final.set()
        await release_tail.wait()
        await ws.send(json.dumps(result('API key.', .4, .4, final=True, speech_final=True)))
        await ws.wait_closed()
    server = await local_server(monkeypatch, recognize)
    events = []
    async def emit(e): events.append(e)
    p = VoicePipeline('key', [], emit, stt_factory=lambda: GrokSTTService(api_key='key'),
                      analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        for i in range(2):
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
            await asyncio.sleep(.03)
            await p.task.queue_frame(InputAudioRawFrame(b'\0' * 12800, 16000, 1))
            await asyncio.sleep(.04)
            await p.task.queue_frame(VADUserStoppedSpeakingFrame())
            await asyncio.sleep(.04)
        await asyncio.wait_for(old_final.wait(), 1)
        await asyncio.sleep(.1)
        assert not [e for e in events if e['type'] == 'endpoint']
        release_tail.set()
        await wait_for(lambda: any(e['type'] == 'endpoint' for e in events))
        assert [e['text'] for e in events if e['type'] == 'endpoint'] == ['Проверь API key.']
    finally:
        release_tail.set()
        await p.close()
        server.close()
        await server.wait_closed()


async def test_ready_timeout_and_stalled_send_are_bounded(monkeypatch):
    async def recognize(ws): await ws.wait_closed()
    server = await local_server(monkeypatch, recognize)
    monkeypatch.setattr(GrokSTTService, 'READY_TIMEOUT_SECONDS', .1)
    events = []
    async def emit(e): events.append(e)
    p = VoicePipeline('key', [], emit, stt_factory=lambda: GrokSTTService(api_key='key'),
                      analyzers_factory=deterministic_analyzers)
    try:
        with pytest.raises(RuntimeError, match='STT'):
            await asyncio.wait_for(p.start(), 2)
    finally:
        await p.close()
        server.close()
        await server.wait_closed()
    class Stalled:
        closed = False
        async def send(self, message): await asyncio.Event().wait()
        async def close(self): self.closed = True
    stt = GrokSTTService(api_key='key')
    transport = Stalled()
    stt._socket = transport
    frames = []
    async def push(frame): frames.append(frame)
    monkeypatch.setattr(stt, 'push_frame', push)
    monkeypatch.setattr(stt, 'WRITE_TIMEOUT_SECONDS', .03)
    await asyncio.wait_for(anext(stt.run_stt(b'\0' * 640)), .5)
    assert transport.closed and len(frames) == 1


def test_long_grok_final_preserves_start_and_tail_beyond_old_16000_cap():
    text='НАЧАЛО '+('Русский English API. '*1000)+' КОНЕЦ'
    frame=GrokTranscriptAssembler().frame(result(text,0,180,final=True,speech_final=True))
    assert frame.text==text and normalize_transcript(frame,1)['text']==text


def test_more_than_256_chunk_finals_can_form_a_long_utterance():
    a=GrokTranscriptAssembler()
    for i in range(300):
        frame=a.frame(result(str(i),i,1,final=True))
    assert frame.text==' '.join(map(str,range(300)))


def test_grok_transcript_overflow_is_explicit():
    with pytest.raises(ValueError,match='слишком длин'):
        GrokTranscriptAssembler().frame(result('я'*65537,0,180,final=True,speech_final=True))


async def test_real_upstream_websocket_accepts_long_text_with_word_metadata(monkeypatch):
    text='я'*65536
    payload=result(text,0,1,final=True,speech_final=True)
    payload['words']=[dict(text='проверка',start=i/1000,end=(i+1)/1000) for i in range(3000)]
    encoded=json.dumps(payload)
    assert len(encoded.encode())>131072
    async def recognize(ws):
        await ws.send(json.dumps(dict(type='transcript.created')))
        async for message in ws:
            if isinstance(message,bytes):await ws.send(encoded)
    server=await local_server(monkeypatch,recognize);events=[]
    async def emit(e):events.append(e)
    p=VoicePipeline('test-key',[],emit,stt_factory=lambda:GrokSTTService(api_key='test-key'),analyzers_factory=deterministic_analyzers)
    try:
        await p.start()
        await p.task.queue_frame(InputAudioRawFrame(b'\0'*6400,16000,1))
        await wait_for(lambda:any(e['type']=='transcript' for e in events))
        assert next(e['text'] for e in events if e['type']=='transcript')==text
        assert not any(e['type']=='error' for e in events)
    finally:
        await p.close();server.close();await server.wait_closed()


@pytest.mark.parametrize('case', ['late_partial', 'resume', 'normal', 'suffix', 'disabled'])
async def test_tail_guard_counts_silence_from_vad_but_waits_for_real_final(monkeypatch, case):
    monkeypatch.setenv('GROK_STT_TAIL_GUARD', '0' if case == 'disabled' else '1')
    monkeypatch.setenv('GROK_STT_FAST_FINALIZE', '0')
    requests, events = [], []
    final = 'Мы гуляли у реки и увидели белку.'

    async def emit(event):
        events.append(event)

    async def recognize(ws):
        await ws.send(json.dumps(dict(type='transcript.created')))
        async for message in ws:
            if isinstance(message, bytes):
                if message[0] == 1:
                    text = 'Мы гуляли у реки' + (' и' if case == 'suffix' else '')
                    await ws.send(json.dumps(result(text, 0, .8)))
                if message[0] == 2:
                    await ws.send(json.dumps(result(final, 0, 2, final=True, speech_final=True)))
            else:
                requests.append(json.loads(message))
                # Keep the actual final pending to detect accidental interim commits.

    server = await local_server(monkeypatch, recognize)
    p = VoicePipeline('key', [], emit, stt_provider='grok', early_review='active',
                      stt_factory=lambda: GrokSTTService(api_key='key'), analyzers_factory=deterministic_analyzers)

    async def pcm(ms, value=0):
        await p.task.queue_frame(InputAudioRawFrame(bytes([value, 0]) * (16 * ms), 16000, 1))

    try:
        await p.start()
        await p.task.queue_frame(VADUserStartedSpeakingFrame())
        await pcm(800)
        await p.task.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=.2))
        await pcm(600)
        await pcm(100, 1)
        await wait_for(lambda: any(e['type'] == 'transcript' for e in events))
        assert not requests
        if case == 'resume':
            await p.task.queue_frame(VADUserStartedSpeakingFrame())
        if case != 'normal':
            await pcm(200)
        if case == 'late_partial':
            await wait_for(lambda: bool(requests), .7)
            await pcm(200)
        await asyncio.sleep(.05)
        assert not any(e['type'] == 'endpoint' for e in events)
        await pcm(400, 2)
        await wait_for(lambda: any(e.get('stable') for e in events))
        if case == 'resume':
            await p.task.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=.2))
        await wait_for(lambda: any(e['type'] == 'endpoint' for e in events))
        assert [e['text'] for e in events if e['type'] == 'endpoint'] == [final]
        assert requests == ([{'type': 'finalize'}] if case == 'late_partial' else [])
    finally:
        await p.close()
        server.close()
        await server.wait_closed()
