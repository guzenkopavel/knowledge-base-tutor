import asyncio,json,os,signal
from websockets.asyncio.server import serve
from .worker import NativeSlot
from .protocol import receive,identity

class AnalysisService:
    def __init__(self,token,aligner=None,reason='model_not_prepared'):
        self.token=token;self.aligner=aligner;self.reason=reason;self.slot=NativeSlot();self.connections=0

    @property
    def readiness(self):
        return {'v':1,'type':'ready','aligner':{'available':bool(self.aligner),'reason':None if self.aligner else self.reason},
            'vap':{'available':False,'reason':'not_admitted_see_model_admission'},
            'pvad':{'available':False,'reason':'not_admitted_see_model_admission'},'capacity':1,'streams':3}

    async def handle(self,socket):
        if socket.request.headers.get('Authorization')!='Bearer '+self.token:
            await socket.close(1008,'Unauthorized');return
        path=socket.request.path
        if path=='/v1/ready':await socket.send(json.dumps(self.readiness));return
        if path!='/v1/align-playback':await socket.close(1008,'Unsupported operation');return
        if self.connections>=3:await socket.close(1013,'Capacity');return
        self.connections+=1
        try:
            h,pcm=await receive(socket)
            result={'status':'unsupported','reason':self.reason} if not self.aligner else await self.slot.run(
                lambda:self.aligner.align(pcm,h['sampleRate'],h['text'],h['playedSamples']))
            result.pop('words',None)
            await socket.send(json.dumps({'v':1,'type':'alignment',**identity(h),**result}))
        except (ValueError,TypeError,KeyError,TimeoutError,json.JSONDecodeError):await socket.close(1008,'Invalid bounded request')
        except Exception:await socket.close(1011,'Analysis unavailable')
        finally:self.connections-=1

async def main():
    token=os.environ.get('VOICE_INPUT_TOKEN','')
    if not token:raise ValueError('VOICE_INPUT_TOKEN required')
    aligner=None;reason='model_not_prepared'
    if os.environ.get('VOICE_ALIGNER_MODEL'):
        try:
            from .aligner import Aligner
            aligner=await asyncio.to_thread(Aligner,os.environ['VOICE_ALIGNER_MODEL'])
        except Exception:reason='model_load_failed'
    service=AnalysisService(token,aligner,reason)
    stop=asyncio.Event();loop=asyncio.get_running_loop()
    for s in (signal.SIGINT,signal.SIGTERM):loop.add_signal_handler(s,stop.set)
    try:os.nice(10)
    except OSError:pass
    async with serve(service.handle,'127.0.0.1',int(os.environ.get('VOICE_ANALYSIS_PORT','4388')),
        origins=[None],max_size=32768,max_queue=4,ping_timeout=5):
        print(json.dumps({'type':'ready','ready':True,**service.readiness}),flush=True)
        await stop.wait()
    service.slot.close()
if __name__=='__main__':asyncio.run(main())
