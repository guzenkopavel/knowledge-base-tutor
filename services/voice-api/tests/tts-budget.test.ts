import test from 'node:test';
import assert from 'node:assert/strict';
import { TtsBudget, TTS_BUDGET_LIMITS, quotaGroup } from '../src/providers/tts-budget.ts';
import {claimTtsOwner} from '../src/providers/tts-owner.ts';
import {mkdtemp,rm,writeFile,utimes} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {openSpeech} from '../src/providers/grok-tts.ts';
import {ttsProvider} from '../src/providers/tts.ts';
import {readConfig,validateConfig} from '../src/config.ts';

const request=(owner:string,group='endpoint:https://api.example',kind:'useful'|'prefetch'='useful',signal=new AbortController().signal)=>({owner,group,kind,signal});

test('configured account admits four RPCs while a different default account stays serial',async()=>{
 const budget=new TtsBudget(),controller=new AbortController(),leases:{release:()=>void}[]=[];
 const jobs=Array.from({length:5},(_,i)=>budget.acquire({...request('call-'+i,'account:xai','useful',controller.signal),maxConcurrent:4}).then(l=>{leases.push(l);return l;}));
 const settled=Promise.allSettled(jobs);
 const independent=await budget.acquire(request('router','account:router'));
 try{
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(budget.state('account:xai'),{running:4,queued:1});
  assert.deepEqual(budget.state('account:router'),{running:1,queued:0});
  leases[0]!.release();await jobs[4];
  assert.deepEqual(budget.state('account:xai'),{running:4,queued:0});
 }finally{controller.abort();for(const lease of leases)lease.release();independent.release();await settled;}
});

test('conflicting explicit capacities cannot multiply one account quota',async()=>{
 const budget=new TtsBudget(),lease=await budget.acquire({...request('first','account:shared'),maxConcurrent:4});
 try{await assert.rejects(budget.acquire({...request('second','account:shared'),maxConcurrent:8}),/configuration_conflict/);}
 finally{lease.release();}
});

test('Grok provider wiring admits four actual HTTP streams and isolates its override from OpenRouter',async t=>{
 let requests=0,unblock!:()=>void;const blocked=new Promise<void>(r=>{unblock=r;});
 t.mock.method(globalThis,'fetch',async()=>{requests++;return new Response(new Uint8Array([1,0]),{headers:{'content-type':'audio/pcm'}});});
 const config=readConfig({TTS_PROVIDER:'grok',XAI_API_KEY:'test',TTS_QUOTA_GROUP:'unit-four-rpc',GROK_TTS_MAX_CONCURRENT:'4'});
 assert.equal(ttsProvider(validateConfig(config)).budget.maxConcurrent,4);
 assert.equal(ttsProvider(validateConfig({...config,TTS_PROVIDER:'openrouter'})).budget.maxConcurrent,1);
 const provider=ttsProvider(config),controller=new AbortController();
 const sessions=await Promise.all(Array.from({length:4},()=>provider.openSpeech({key:'test',model:'grok-voice-tts',voice:'carina',url:provider.url,
  signal:controller.signal,onAudio:()=>blocked,onSegmentEnd(){}})));
 const pending=sessions.map(s=>{s.append('Проверка.');return s.finish();});const settled=Promise.allSettled(pending);
 try{await new Promise(r=>setImmediate(r));assert.equal(requests,4);unblock();await Promise.all(pending);}
 finally{unblock();controller.abort();sessions.forEach(s=>s.close());await settled;}
});

test('one actual RPC per account group, independent accounts and idempotent release',async()=>{
 const budget=new TtsBudget(),first=await budget.acquire(request('A'));
 let secondStarted=false;const second=budget.acquire(request('B')).then(l=>{secondStarted=true;return l;});
 const independent=await budget.acquire(request('C','another-account'));
 assert.equal(secondStarted,false);assert.deepEqual(budget.state('endpoint:https://api.example'),{running:1,queued:1});
 independent.release();first.release();first.release();const lease=await second;
 assert.equal(secondStarted,true);assert.equal(budget.state('endpoint:https://api.example').running,1);
 lease.release();assert.deepEqual(budget.state('endpoint:https://api.example'),{running:0,queued:0});
 assert.equal(TTS_BUDGET_LIMITS.maxConcurrent,1);assert.equal(TTS_BUDGET_LIMITS.maxQueued,12);
});

test('round robin between three calls favors useful audio over prefetch',async()=>{
 const budget=new TtsBudget(),active=await budget.acquire(request('A'));
 const seen:string[]=[];
 const jobs=[request('A'),request('A',undefined,'prefetch'),request('B'),request('C')].map(r=>budget.acquire(r).then(l=>{seen.push(r.owner+':'+r.kind);l.release();}));
 active.release();await Promise.all(jobs);
 assert.deepEqual(seen,['B:useful','C:useful','A:useful','A:prefetch']);
});

test('queue is bounded and only one waiting prefetch is allowed per call',async()=>{
 const budget=new TtsBudget(),active=await budget.acquire(request('active'));
 const prefetch=budget.acquire(request('A',undefined,'prefetch'));
 await assert.rejects(budget.acquire(request('A',undefined,'prefetch')),/prefetch_exists/);
 const jobs=Array.from({length:11},(_,i)=>budget.acquire(request('call-'+i)));
 await assert.rejects(budget.acquire(request('overflow')),/queue_full/);
 active.release();for(const job of jobs){const l=await job;l.release();}const l=await prefetch;l.release();
 assert.equal(budget.state('endpoint:https://api.example').queued,0);
});

test('newly arriving calls cannot continually overtake an older waiting call',async()=>{
 const budget=new TtsBudget(),active=await budget.acquire(request('A'));
 const old=budget.acquire(request('A'));const b=budget.acquire(request('B'));const c=budget.acquire(request('C'));
 active.release();const first=await b;const newcomer=budget.acquire(request('D'));first.release();
 const second=await c;second.release();const older=await old;
 assert.equal(budget.state('endpoint:https://api.example').queued,1);older.release();const last=await newcomer;last.release();
});

test('useful and prefetch deadlines are separately bounded; expired jobs never dispatch',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const budget=new TtsBudget(),active=await budget.acquire(request('A'));
 const prefetch=assert.rejects(budget.acquire(request('B',undefined,'prefetch')),/queue_timeout/);
 const useful=assert.rejects(budget.acquire(request('C')),/queue_timeout/);
 t.mock.timers.tick(500);await prefetch;assert.equal(budget.state('endpoint:https://api.example').queued,1);
 t.mock.timers.tick(1000);await useful;active.release();
 assert.deepEqual(budget.state('endpoint:https://api.example'),{running:0,queued:0});
});

test('cancel before dispatch removes the job; active abort does not falsely free remote capacity',async()=>{
 const budget=new TtsBudget(),controller=new AbortController();
 const active=await budget.acquire(request('A',undefined,'useful',controller.signal));
 const queuedController=new AbortController();const removed=assert.rejects(budget.acquire(request('B',undefined,'useful',queuedController.signal)),{name:'AbortError'});
 queuedController.abort();await removed;controller.abort();
 assert.equal(active.signal.aborted,true);assert.equal(budget.state('endpoint:https://api.example').running,1);
 active.release();assert.equal(budget.state('endpoint:https://api.example').running,0);
});

test('stopping an owner cancels its pending/active work and leaves other calls alone',async()=>{
 const budget=new TtsBudget(),active=await budget.acquire(request('A'));
 const pending=assert.rejects(budget.acquire(request('A')),{name:'AbortError'});
 const other=budget.acquire(request('B'));budget.stopOwner('A');await pending;
 assert.equal(active.signal.aborted,true);active.release();const lease=await other;assert.equal(lease.signal.aborted,false);lease.release();
});

test('default quota identity groups endpoint/account routes, not model, voice or API key',()=>{
 assert.equal(quotaGroup('https://api.x.ai/v1/tts'),quotaGroup('https://api.x.ai/other-model'));
 assert.notEqual(quotaGroup('https://api.x.ai/v1/tts'),quotaGroup('https://api.fish.audio/v1/tts'));
 assert.equal(quotaGroup('https://endpoint-1/','our-account'),quotaGroup('https://endpoint-2/','our-account'));
 assert.ok(!quotaGroup('https://endpoint-1/').includes('key'));
});

test('local offline generation excludes known API owners, prunes dead owners, releases on failure',async t=>{
 const directory=await mkdtemp(join(tmpdir(),'tts-owner-test-'));t.after(()=>rm(directory,{recursive:true,force:true}));
 await writeFile(join(directory,'dead.json'),JSON.stringify({pid:99999999,kind:'api',groups:['account:one']}));
 const api=await claimTtsOwner({kind:'api',groups:['account:one']},directory);
 await assert.rejects(claimTtsOwner({kind:'offline',groups:['account:one']},directory),/Активен другой локальный/);
 const independent=await claimTtsOwner({kind:'offline',groups:['account:two']},directory);await independent();await api();await api();
 const offline=await claimTtsOwner({kind:'offline',groups:['account:one']},directory);
 await assert.rejects(claimTtsOwner({kind:'api',groups:['account:one']},directory),/Активен другой локальный/);await offline();
});

test('local admission recovers an abandoned empty lock after the stale interval',async t=>{
 const directory=await mkdtemp(join(tmpdir(),'tts-owner-empty-'));t.after(()=>rm(directory,{recursive:true,force:true}));
 const lock=join(directory,'admission.lock'),old=new Date(Date.now()-31000);
 await writeFile(lock,'');await utimes(lock,old,old);
 const release=await claimTtsOwner({kind:'api',groups:['account:one']},directory);await release();
});

test('HTTP 429 and funding fail explicitly once, release the slot and do not retry another route',async()=>{
 for(const status of [429,402]){
  let attempts=0;
  const settings={language:'auto' as const,speed:1.05,optimize_streaming_latency:1 as const};
  const options={key:'not-a-real-key',model:'grok-voice-tts',voice:'carina',url:'https://budget-test.invalid',signal:new AbortController().signal,onAudio(){},onSegmentEnd(){}};
  const failed=await openSpeech(options,settings,async()=>{attempts++;return new Response(null,{status});});
  failed.append('Ответ.');await assert.rejects(failed.finish(),new RegExp('HTTP '+status));failed.close();assert.equal(attempts,1);
  const next=await openSpeech({...options,signal:new AbortController().signal},settings,async()=>{attempts++;return new Response(new Uint8Array([1,0]),{headers:{'content-type':'audio/pcm'}});});
  next.append('Следующий.');await next.finish();next.close();assert.equal(attempts,2);
 }
});
