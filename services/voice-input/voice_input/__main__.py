import asyncio, json, os, signal, sys
# Use macOS/system DNS, including VPN changes, before gRPC initializes its resolver.
os.environ.setdefault('GRPC_DNS_RESOLVER','native')
from functools import partial
from loguru import logger
logger.remove(); logger.add(sys.stderr,level='WARNING')
from websockets.asyncio.server import serve
from .runtime import doctor
from .protocol import parse_command,validate_pcm,StartCommand,MuteCommand,EndCommand,InputAudioCommand,VoiceEnvelope,Hypothesis
from .pipeline import VoicePipeline

class VoiceService:
    def __init__(self,key,pipeline_factory=VoicePipeline,*,max_calls=3):
        if not 1 <= max_calls <= 8: raise ValueError('Invalid call capacity')
        self.key=key; self.factory=pipeline_factory; self.max_calls=max_calls; self.active=0
        self.slots=asyncio.BoundedSemaphore(max_calls)
        self.analysis_url=None;self.alignment_ready=False
    async def handle(self,socket):
        # Node admits calls first. Its released slot may still be tearing down here.
        # Wait briefly for cleanup without running more acoustic pipelines than allowed.
        try: await asyncio.wait_for(self.slots.acquire(),4)
        except TimeoutError:
            await socket.close(1013,'Call capacity reached'); return
        self.active+=1; pipeline=None; seq=0
        version={'voice-input.v2':2,'voice-input.v3':3}.get(getattr(socket,'subprotocol',None),1)
        try:
            start=parse_command(await asyncio.wait_for(socket.recv(),3),version)
            if not isinstance(start,StartCommand): raise ValueError('Start required')
            async def emit(event):
                nonlocal seq
                if event['type']=='hypothesis':
                    if version==1:return
                    seq+=1
                    envelope=Hypothesis.model_validate({'v':2,'callId':start.callId,'seq':seq,'audioMs':pipeline.audio_ms,**event})
                    await socket.send(json.dumps({**envelope.model_dump(),'v':version},ensure_ascii=False));return
                seq+=1
                envelope=VoiceEnvelope.validate_python({'v':1,'callId':start.callId,'seq':seq,
                    'audioMs':pipeline.audio_ms if pipeline else 0,**event})
                data=envelope.model_dump(exclude={'acousticCue', 'cueStartMs', 'speakerEvidence'} - event.keys());data['v']=version
                if version==3 and event['type']=='endpoint':
                    data['boundary']={'inputEpoch':pipeline.generation,'revision':pipeline.hypothesis.revision,'endSample':pipeline.stop_sample,**getattr(pipeline,'review_result',{})}
                if version>=2 and event['type']=='ready':data['capabilities']={'stableHypothesisV1':True,'alignPlaybackV1':self.alignment_ready,**({'speakerDiarizationV1':True} if start.diarization else {})}
                await socket.send(json.dumps(data,ensure_ascii=False))
            if start.diarization and version<2:raise ValueError('Diarization requires v2')
            review = start.earlyReview if version==3 and not start.diarization else 'off'
            pipeline=self.factory(self.key,start.keyterms,emit,**({'early_review':review} if review!='off' else {}),**({'laughter':True} if start.acousticCues else {}),**({'live_laughter':True} if start.acousticCues and start.liveLaughter else {}),**({'diarization':True} if start.diarization else {}))
            await pipeline.start()
            await emit({'type':'ready','model':'smart-turn-v3.2-cpu'})
            async for raw in socket:
                if isinstance(raw,bytes): await pipeline.feed(validate_pcm(raw)); continue
                command=parse_command(raw,version)
                if isinstance(command,MuteCommand): await pipeline.mute(command.muted)
                elif isinstance(command,InputAudioCommand):
                    import base64
                    pcm=base64.b64decode(command.pcm,validate=True)
                    if not pcm or len(pcm)>4800:raise ValueError('PCM frame too large')
                    await pipeline.feed(validate_pcm(pcm),start_sample=command.startSample)
                elif isinstance(command,EndCommand): break
                else: raise ValueError('Duplicate start')
        except Exception as exc:
            import traceback
            frames=traceback.extract_tb(exc.__traceback__)
            logger.warning('Voice session failed: {} at {}',type(exc).__name__,[(f.name,f.lineno) for f in frames])
            # Provider exceptions can contain auth URLs; never return/log their repr.
            await socket.close(1011,'Voice input unavailable')
        finally:
            try:
                if pipeline: await pipeline.close()
            finally:
                self.active-=1; self.slots.release()

async def handle_authenticated(socket,service,token):
    if socket.request.headers.get('Authorization')!='Bearer '+token:
        await socket.close(1008,'Unauthorized'); return
    if socket.request.path=='/v1/align-playback':
        from .alignment import proxy
        await proxy(socket,service.analysis_url,token);return
    await service.handle(socket)

def select_subprotocol(_connection,offered):
    if 'voice-input.v3' in offered:return 'voice-input.v3'
    return 'voice-input.v2' if 'voice-input.v2' in offered else None

async def run_service():
    token=os.environ.get('VOICE_INPUT_TOKEN','')
    if len(token)<16: raise ValueError('Missing local authentication token')
    provider=os.environ.get('STT_PROVIDER','deepgram')
    if provider not in ('deepgram','yandex','vosk','whisper-mlx','grok'):raise ValueError('Unsupported STT provider')
    if provider == 'whisper-mlx':
        from .whisper_stt import load_engine
        load_engine()
    if provider == 'vosk':
        from .vosk_stt import load_model
        load_model()
    key_name={'yandex':'YANDEX_API_KEY','grok':'XAI_API_KEY'}.get(provider,'DEEPGRAM_API_KEY')
    key=os.environ.get(key_name,'')
    if provider=='grok':
        from .grok_stt import endpointing_ms
        if not key:raise ValueError('Grok STT: нужен XAI_API_KEY')
        endpointing_ms()  # Reject invalid configuration before reporting readiness.
    model={'yandex':os.environ.get('YANDEX_STT_MODEL','general'),
           'grok':os.environ.get('GROK_STT_MODEL','grok-voice-transcribe-2.0')}.get(provider,os.environ.get('DEEPGRAM_MODEL','nova-3'))
    factory=partial(VoicePipeline,stt_provider=provider,stt_model=model)
    info=doctor(); service=VoiceService(key,pipeline_factory=factory,max_calls=int(os.environ.get('MAX_CONCURRENT_CALLS','3')))
    service.analysis_url=os.environ.get('VOICE_ANALYSIS_URL')
    if service.analysis_url:
        import re
        if not re.fullmatch(r'ws://127\.0\.0\.1:[1-9]\d{0,4}',service.analysis_url):raise ValueError('Analysis must use loopback')
        from .alignment import available
        service.alignment_ready=await available(service.analysis_url,token)
    stop=asyncio.Event(); loop=asyncio.get_running_loop()
    for sig in (signal.SIGINT,signal.SIGTERM): loop.add_signal_handler(sig,stop.set)
    async def handle(socket):
        await handle_authenticated(socket,service,token)
    async with serve(handle,'127.0.0.1',int(os.environ.get('VOICE_INPUT_PORT','4371')),
                     origins=[None],subprotocols=['voice-input.v3','voice-input.v2'],select_subprotocol=select_subprotocol,max_size=131072,max_queue=16):
        print(json.dumps({'type':'ready',**info}),flush=True)
        await stop.wait()

async def check_stt():
    if os.environ.get('STT_PROVIDER') == 'whisper-mlx':
        from .whisper_stt import load_engine, DEFAULT_MODEL
        load_engine()
        print(json.dumps({'ready':True,'provider':'whisper-mlx','model':os.environ.get('WHISPER_MLX_MODEL',DEFAULT_MODEL)}))
        return
    if os.environ.get('STT_PROVIDER') == 'vosk':
        from .vosk_stt import load_model
        load_model()
        print(json.dumps({'ready': True, 'provider': 'vosk'}))
        return
    from pipecat.processors.frame_processor import FrameProcessorSetup
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.utils.asyncio.task_manager import TaskManager
    provider=os.environ.get('STT_PROVIDER','yandex')
    if provider=='grok':
        from .grok_stt import GrokSTTService, DEFAULT_MODEL
        service=GrokSTTService(api_key=os.environ.get('XAI_API_KEY',''),model=os.environ.get('GROK_STT_MODEL',DEFAULT_MODEL))
    else:
        from .yandex_stt import YandexSTTService
        service=YandexSTTService(api_key=os.environ.get('YANDEX_API_KEY',''),model=os.environ.get('YANDEX_STT_MODEL','general'))
    try:
        await service.setup(FrameProcessorSetup(clock=SystemClock(),task_manager=TaskManager(),pipeline_worker=None))
        print(json.dumps({'ready':True,'provider':provider,'model':service._settings.model}))
    except Exception:
        print(json.dumps({'ready':False,'provider':provider}));raise SystemExit(1)
    finally:await service.cleanup()

def prepare_stt():
    import platform
    if platform.system()!='Darwin' or platform.machine()!='arm64':
        raise RuntimeError('whisper-mlx требует Apple Silicon; выберите другой STT_PROVIDER')
    from .whisper_stt import DEFAULT_MODEL, load_engine
    from pathlib import Path
    from huggingface_hub import snapshot_download
    selected=os.environ.get('WHISPER_MLX_MODEL',DEFAULT_MODEL)
    if not Path(selected).expanduser().is_dir():
        snapshot_download(repo_id=selected,allow_patterns=['config.json','weights.safetensors'])
    load_engine()
    print(json.dumps({'ready':True,'provider':'whisper-mlx','model':selected}))

if __name__=='__main__':
    if '--doctor' in sys.argv: print(json.dumps(doctor()))
    elif '--prepare-stt' in sys.argv: prepare_stt()
    elif '--check-stt' in sys.argv: asyncio.run(check_stt())
    else: asyncio.run(run_service())
