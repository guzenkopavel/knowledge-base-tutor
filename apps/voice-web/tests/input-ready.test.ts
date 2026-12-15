import test from 'node:test';
import assert from 'node:assert/strict';
import {CallSession} from '../src/call-session.ts';

for(const modern of [true,false])for(const offset of [0,250,500,1000]){
 test('capture opens at readiness, delay '+offset+' ms, modern='+modern,()=>{
  const call=new CallSession(),sent:string[]=[];
  const fixture=call as unknown as {receive:(raw:string)=>void;sendAudio:(pcm:Int16Array,start:number)=>void;telemetry:boolean;websocket:unknown};
  fixture.telemetry=true;
  fixture.websocket={readyState:WebSocket.OPEN,send:(data:string)=>sent.push(data)};
  const emit=(data:unknown)=>fixture.receive(JSON.stringify(data));
  emit({type:'call_info',callId:'8e951a26-2310-46df-99ba-e570f9f92db0',...(modern&&{dialogueTiming:1})});
  emit({type:'state',state:'connecting'});
  fixture.sendAudio(new Int16Array([12]),0);
  assert.equal(sent.length,0);
  if(modern)emit({type:'state',state:'connecting',inputReady:true});
  else emit({type:'state',state:'speaking'});
  const sample=24000+offset*24;
  fixture.sendAudio(new Int16Array([41]),sample);
  assert.deepEqual(sent.map(s=>JSON.parse(s)),[{type:'input_audio',startSample:sample,pcm:'KQA='}]);
 });
}
