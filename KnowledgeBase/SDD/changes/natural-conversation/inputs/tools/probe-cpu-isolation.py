"""Compare production MLX decoding with/without a separate CPU aligner.

Run with the voice-input venv, PYTHONPATH=services/voice-input. Arguments:
16 kHz WAV, known text, local aligner directory, output JSON. No downloads.
"""
import asyncio,json,os,sys,time,wave
from pathlib import Path
from voice_input.whisper_stt import load_engine

CHILD = '''
import json,sys,time,resource
from voice_analysis.aligner import Aligner
model=Aligner(sys.argv[1])
pcm=open(sys.argv[2],'rb').read()
print('ready',flush=True)
for line in sys.stdin:
 at=time.monotonic()
 r=model.align(pcm,16000,sys.argv[3],len(pcm)//2//2)
 print(json.dumps({'ms':round((time.monotonic()-at)*1000),'status':r['status'],'prefix':r['prefix'],'rssMaxBytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}),flush=True)
'''

async def main():
    wav,text,model,output=sys.argv[1:]
    with wave.open(wav) as f:
        assert f.getframerate()==16000 and f.getsampwidth()==2 and f.getnchannels()==1
        pcm=f.readframes(f.getnframes())
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.pcm') as audio:
        audio.write(pcm);audio.flush()
        child=await asyncio.create_subprocess_exec('services/voice-analysis/.venv/bin/python','-u','-c',CHILD,model,audio.name,text,
            env={**os.environ,'PYTHONPATH':'services/voice-analysis'},stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE)
        engine=load_engine();rows=[]
        try:
            assert (await asyncio.wait_for(child.stdout.readline(),20)).strip()==b'ready'
            async def decode():
                at=time.monotonic();r=await engine.transcribe(pcm,'')
                return {'ms':round((time.monotonic()-at)*1000),'text':r.get('text')}
            await decode()
            for repetition in range(3):
                for active in (False,True):
                    align=None
                    if active:
                        child.stdin.write(b'align\n');await child.stdin.drain()
                        align=asyncio.create_task(child.stdout.readline())
                    at=time.monotonic()
                    primary=await asyncio.gather(*(decode() for _ in range(3)))
                    result=json.loads(await asyncio.wait_for(align,5)) if align else None
                    rows.append({'repetition':repetition+1,'cpuAlignment':active,'primary':primary,'alignment':result,'batchMs':round((time.monotonic()-at)*1000)})
            report={'scope':'one production MLX engine with three simultaneous final requests; optional aligner in a separate process; synthetic request scheduling, real Sulafat PCM; not a full call load','rows':rows}
            Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
            print(json.dumps(report,ensure_ascii=False))
        finally:
            engine.close();child.stdin.close();await child.wait()

asyncio.run(main())
