import test from 'node:test';
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {execFileSync} from 'node:child_process';
import {mkdirSync,mkdtempSync,readFileSync,readdirSync,rmSync,symlinkSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {WebSocket} from 'ws';
import {courseServer} from '../src/course-call.ts';
import {speech as currentSpeech} from '@voice/voice-protocol/course-v2';
import {lessonApi} from '../../../apps/courses-web/src/lesson-api.ts';

const root=resolve(import.meta.dirname,'../../..');
const origin='http://127.0.0.1:18650';

test('historical and current Web/Voice exchange only their negotiated course protocol',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'course-mixed-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  // v1 is unchanged. Each server loads its own v2 definitions, so optional
  // additions can be checked for interoperability without assuming equality.
  const v1='packages/voice-protocol/course-v1.ts';
  assert.deepEqual(readFileSync(join(root,v1)),execFileSync('git',['show','a685864:'+v1],{cwd:root}));
  const archive=execFileSync('git',['archive','a685864','services/voice-api/src','apps/courses-web/src/lesson-api.ts','packages/voice-protocol'],{cwd:root,maxBuffer:32*1024*1024});
  execFileSync('tar',['-x','-C',dir],{input:archive});
  const modules=join(dir,'node_modules');
  mkdirSync(join(modules,'@voice'),{recursive:true});
  for(const entry of readdirSync(join(root,'node_modules'))){
    if(entry!=='@voice')symlinkSync(join(root,'node_modules',entry),join(modules,entry),'dir');
  }
  for(const entry of readdirSync(join(root,'node_modules/@voice'))){
    const target=entry==='voice-protocol'?join(dir,'packages/voice-protocol'):join(root,'node_modules/@voice',entry);
    symlinkSync(target,join(modules,'@voice',entry),'dir');
  }
  const oldSpeech=(await import(pathToFileURL(join(dir,'packages/voice-protocol/course-v2.ts')).href)).speech;
  const legacy={status:'accepted',text:'Hello',contentRev:'rev',protected:true};
  const extended={...legacy,externalTts:{version:1,allowed:true,purpose:'card'}};
  assert.deepEqual(currentSpeech.parse(oldSpeech.parse(legacy)),legacy);
  assert.deepEqual(oldSpeech.parse(currentSpeech.parse(extended)),legacy);
  assert.equal(currentSpeech.parse(legacy).externalTts?.allowed,undefined);
  writeFileSync(join(dir,'package.json'),'{"type":"module"}');
  const oldVoice=await import(pathToFileURL(join(dir,'services/voice-api/src/course-call.ts')).href);
  const oldWeb=await import(pathToFileURL(join(dir,'apps/courses-web/src/lesson-api.ts')).href);
  for(const web of [oldWeb.lessonApi,lessonApi]){
    const calls: {url:string,body:unknown}[]=[];
    const original=globalThis.fetch;
    globalThis.fetch=async (input,init)=>{
      calls.push({url:String(input),body:JSON.parse(String(init?.body))});
      return new Response('{}',{status:200,headers:{'content-type':'application/json'}});
    };
    try{
      const api=web('enrollment');
      const lesson={lessonId:'lesson',generation:1,modeRev:'m',scopeRev:'s'};
      const write={version:1,csrf:'csrf',key:'unique-key'};
      await api.open(lesson as never,write as never);
      await api.openLive(lesson as never,write as never);
    }finally{globalThis.fetch=original;}
    assert.equal(calls[0].url,'/v1/courses/enrollments/enrollment/lesson/calls');
    assert.equal(calls[1].url,'/v1/courses/enrollments/enrollment/lesson/live-calls');
    assert.equal((calls[1].body as {protocol:string}).protocol,'course.v2');
  }
  for(const factory of [oldVoice.courseServer,courseServer]){
    const seen:string[]=[];
    const ingress=async (e:{type:string})=>{
      seen.push(e.type);
      return {status:'accepted',generation:1,scopeRev:'scope',deliveryId:'delivery'};
    };
    const server=factory({origin,port:0,inputUrl:'',inputToken:'',ingress,liveIngress:ingress,
      connect:async()=>({version:2,sendAudio(){},mute(){},close(){}})} as never);
    await once(server,'listening');
    const address=server.address();
    assert.ok(address&&typeof address!=='string');
    try{
      for(const version of [1,2]){
        const ws=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v'+version,{origin});
        const messages:{type:string}[]=[];
        ws.on('message',raw=>messages.push(JSON.parse(raw.toString())));
        await once(ws,'open');
        ws.send(JSON.stringify({type:'course.v'+version+'.open',callId:'call',ticket:'ticket'}));
        for(let i=0;i<200&&!messages.some(m=>m.type==='course.v'+version+'.ready');i++)await delay(10);
        assert.ok(messages.some(m=>m.type==='course.v'+version+'.ready'));
        const closed=once(ws,'close');
        ws.send(JSON.stringify({type:'course.v'+(3-version)+'.mute',muted:true}));
        await closed;
      }
      assert.deepEqual(seen,['course.v1.open','course.v1.closed','course.v2.open','course.v2.closed']);
    }finally{await new Promise<void>(r=>server.close(()=>r()));}
  }
});

test('voice without live ingress refuses v2 while preserving v1',async t=>{
  const server=courseServer({origin,port:0,inputUrl:'',inputToken:'',
    connect:async()=>({version:2,sendAudio(){},mute(){},close(){}}),
    ingress:async()=>({status:'accepted',generation:1,scopeRev:'scope',deliveryId:'delivery'})});
  await once(server,'listening');
  t.after(()=>server.close());
  const address=server.address();
  assert.ok(address&&typeof address!=='string');
  const unsupported=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v2',{origin});
  await once(unsupported,'error');
  const supported=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v1',{origin});
  const ready=once(supported,'message');
  await once(supported,'open');
  supported.send(JSON.stringify({type:'course.v1.open',callId:'call',ticket:'ticket'}));
  const [raw]=await ready;
  assert.equal(JSON.parse(raw.toString()).type,'course.v1.ready');
  const closed=once(supported,'close');
  supported.close();
  await closed;
});
