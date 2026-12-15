import json
import pytest
from websockets.asyncio.server import serve
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from voice_analysis.__main__ import AnalysisService

async def test_unavailable_models_are_explicit_and_never_receive_an_invented_analysis():
    service=AnalysisService('local-test-token')
    async with serve(service.handle,'127.0.0.1',0) as server:
        url='ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async with connect(url+'/v1/ready',additional_headers={'Authorization':'Bearer local-test-token'}) as ws:
            ready=json.loads(await ws.recv())
            assert ready['v']==1 and ready['capacity']==1 and ready['streams']==3
            assert all(ready[k]['available'] is False for k in ('aligner','vap','pvad'))
        async with connect(url+'/v1/align-playback',additional_headers={'Authorization':'Bearer local-test-token'}) as ws:
            await ws.send(json.dumps(dict(v=1,type='align',callId='a',turnId=1,segmentId=0,revision=1,sampleRate=16000,playedSamples=1,bytes=2,text='Снег.')))
            await ws.send(b'\0\0');await ws.send(json.dumps(dict(v=1,type='end')))
            result=json.loads(await ws.recv());assert result['status']=='unsupported' and result['callId']=='a'
            assert 'prefix' not in result
        async with connect(url+'/v1/ready') as ws:
            with pytest.raises(ConnectionClosed) as error:await ws.recv()
            assert error.value.rcvd.code==1008
    service.slot.close()
