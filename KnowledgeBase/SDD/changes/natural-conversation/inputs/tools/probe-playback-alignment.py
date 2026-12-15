"""Probe actual browser-rendered Sulafat, and collision with a shared native decoder."""
import asyncio,json,time,wave,threading,os,sys
from pathlib import Path
from voice_input.whisper_stt import WhisperEngine,load_engine
import mlx_whisper

async def main():
    with wave.open(sys.argv[1]) as f:
        assert f.getframerate()==16000 and f.getsampwidth()==2
        pcm=f.readframes(f.getnframes())
    model=load_engine().model_path
    started=threading.Event()
    def decode(audio,**kw):
        started.set()
        return mlx_whisper.transcribe(audio,word_timestamps=True,**kw)
    engine=WhisperEngine(model,transcriber=decode)
    rows=[]
    try:
        for seconds in (1.2,2.4,4.8):
            at=time.perf_counter();r=await engine.transcribe(pcm[:int(seconds*32000)],'')
            rows.append(dict(seconds=seconds,ms=round((time.perf_counter()-at)*1000),text=r.get('text'),words=[w for s in r.get('segments',[]) for w in s.get('words',[])]))
        started.clear();at=time.perf_counter()
        align=asyncio.create_task(engine.transcribe(pcm,''))
        await asyncio.to_thread(started.wait,1)
        entered=time.perf_counter()
        async def primary():
            begin=time.perf_counter();await engine.transcribe(pcm[:64000],'');return round((time.perf_counter()-begin)*1000)
        finals=await asyncio.gather(*(primary() for _ in range(3)))
        await align
        report=dict(scope='shared MLX prototype; synthetic primary load; actual browser-rendered Sulafat',rows=rows,primaryAfterAlignmentMs=finals,alignmentHeadStartMs=round((entered-at)*1000),verdict='not admitted: a newly arrived primary STT cannot preempt native alignment')
        Path(sys.argv[2]).write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps({k:v for k,v in report.items() if k!='rows'}))
    finally:engine.close()

asyncio.run(main())
