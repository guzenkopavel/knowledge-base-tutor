import assert from 'node:assert/strict';
import test,{type TestContext} from 'node:test';
import {mkdtemp,readdir,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {TestReportExecutor,reportStore,reportCommands} from '../../../projects/voice-integration-pilot/report-jobs.ts';
import {bindProductTurn} from '../src/product-turn.ts';
import {speechQueue} from '../src/providers/speech-queue.ts';
import {phraseText} from '../src/waiting-phrases.ts';
import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import type {ProductAdmission,ProductScope} from '../src/product-access.ts';

const start='Подтверждаю создание отчёта.',status='Статус отчёта?',cancel='Отмени отчёт.';
const input={turnId:1,modality:'voice' as const,speaker:'primary' as const};
const signal=new AbortController().signal;
async function fixture(t:TestContext){
  const root=await mkdtemp(join(tmpdir(),'voice-job-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const product=await reportStore(join(root,'product')),runs=await reportStore(join(root,'executor'));
  const keys=async()=>(await readdir(runs)).filter(x=>x.endsWith('.run')).map(x=>x.slice(0,-4));
  const controls={time:1,active:true,id:'intent-001',confirmed:true};
  const now=()=>controls.time;
  const executor=new TestReportExecutor(runs,now);
  const abort=new AbortController();
  const admission:ProductAdmission={signal:abort.signal,current:()=>controls.active,scope:{
    applicationId:'voice-pilot',tenantId:'pilot',subjectId:'alice',contactId:'test',channelId:'web',
    recipientId:'device',audience:['device'],actions:['call','generation'],personaIds:['liora'],
    revision:'one',expiresAt:Date.now()+60_000}};
  function connect(worker=executor,patch:Partial<ProductScope>={},character='anna'){
    const scope={...admission.scope,...patch};
    const command=reportCommands(product,worker,scope,character,()=>controls.confirmed?{intentId:controls.id,until:1000}:null,now);
    const read=bindProductTurn({...admission,scope},character,'call',undefined,()=>({
      command,verifiedAuthor:()=>scope.subjectId,current:()=>controls.active,timeoutMs:1000}))!;
    return {read,ask:async(text:string)=>(await read(input,text,signal)).answer};
  }
  return {keys,controls,executor,abort,connect,restart:()=>new TestReportExecutor(runs,now)};
}

test('lost start and consumer restart reuse one execution, a new intent starts a second job',async t=>{
  const f=await fixture(t);
  const original=f.executor.start.bind(f.executor);
  t.mock.method(f.executor,'start',async(...args:Parameters<typeof original>)=>{
    await original(...args);throw new Error('dropped receipt');
  });
  assert.match((await f.connect().ask(start))!,/не подтверждено/);
  const worker=f.restart(),{ask}=f.connect(worker);
  assert.deepEqual(await Promise.all([ask(start),ask(status)]),['Отчёт ещё готовится.','Отчёт ещё готовится.']);
  const [key]=await f.keys();
  assert.equal((await f.keys()).length,1);
  assert.equal(await ask(cancel),'Запрошена отмена.');
  const results=await Promise.all([worker.finish(key,'cancelled'),worker.finish(key,'completed')]);
  assert.equal(results[0],results[1]);
  assert.equal(await ask(status),results[0]==='cancelled'?'Задание отменено.':'Отчёт готов. Проверка завершена.');
  f.controls.id='intent-002';
  await Promise.all([ask(start),ask(start)]);
  assert.equal((await f.keys()).length,2);
  f.controls.time=1001;
  assert.equal(await ask(status),'Срок задания истёк.');
  assert.equal(await ask(start),'Срок задания истёк.');
});

test('confirmation, private recipient, access, explicit rejection, late completion and rollback',async t=>{
  const f=await fixture(t);
  const {ask,read}=f.connect();
  f.controls.confirmed=false;
  assert.match((await ask(start))!,/Нет подтверждённого/);
  f.controls.confirmed=true;
  await read({...input,speaker:'guest'},start,signal);
  await read({...input,speaker:'unknown'},start,signal);
  await read(input,start,AbortSignal.abort());
  await f.connect(f.executor,{actions:['call']}).ask(start);
  assert.deepEqual(await f.keys(),[]);
  assert.equal(await ask(start),'Задание принято.');
  const [key]=await f.keys();
  for(const foreign of [f.connect(f.executor,{subjectId:'bob'}),f.connect(f.executor,{contactId:'other'}),
    f.connect(f.executor,{recipientId:'other',audience:['other']}),f.connect(f.executor,{},'other')]){
    assert.equal(await foreign.ask(status),'Нет подтверждённого задания.');
    assert.equal(await foreign.ask(cancel),'Нет подтверждённого задания.');
  }
  assert.equal(await ask(cancel),'Запрошена отмена.');
  await f.executor.finish(key,'cancelled');
  assert.equal(await f.executor.finish(key,'completed'),'cancelled');
  f.controls.id='intent-003';
  await ask(start);
  const second=(await f.keys()).find(k=>k!==key)!;
  await f.executor.finish(second,'rejected');
  assert.equal(await ask(status),'Исполнитель отказал.');
  f.controls.id='intent-004';f.controls.active=false;
  await ask(start);f.controls.active=true;f.abort.abort();
  await ask(start);
  assert.equal((await f.keys()).length,2);
  assert.equal(await f.restart().status(second),'rejected');
  await assert.rejects(f.executor.status('../invalid'));
});

test('interrupting speech leaves the job running, no model invocation on a command or unsolicited delivery',async t=>{
  const f=await fixture(t);
  const {read}=f.connect();
  let requests=0,sounded=false,interrupted=false;
  const replies:string[]=[];
  const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',VOICE_ENGINE:'legacy',
    DEEPGRAM_API_KEY:'test',WAITING_PHRASES_MODE:'off',TTS_PROVIDER:'yandex',YANDEX_API_KEY:'test',GLM_VOICE_OUTPUT:'stream'});
  const call=new CallSession(config,event=>{
    if(event.type==='audio'&&event.text==='Задание принято.')sounded=true;
    if(event.type==='interrupt')interrupted=true;
    if(event.type==='transcript'&&event.role==='assistant')replies.push(event.text);
  },()=>{},{readTurn:read,
    stt:async()=>({sendAudio(){},close(){}}),
    phrases:{get:kind=>({text:phraseText[kind],chunks:[{text:phraseText[kind],segmentId:0,sampleRate:24000,pcm:'AQA='}]})},
    speech:async options=>speechQueue(options,async(text,id,_signal,onAudio)=>{
      await onAudio({text,pcm:'AQA=',sampleRate:24000,segmentId:id});options.onSegmentEnd(id,text);
    }),
    llm:{chat:async(_messages,tools,_signal,onText,options)=>{
    assert.ok(options?.stream);onText?.(start);
    requests++;assert.deepEqual(tools,[]);return {role:'assistant',content:start};
  }}});
  t.after(()=>call.end('test'));
  await call.start({mode:'voice',sampleRate:24000,greeting:phraseText.greeting,playbackFlowControl:true});
  call.playbackDone(call.diagnosticContext.turnId);
  await call.text(start);assert.ok(sounded);interrupted=false;call.interrupt();assert.ok(interrupted);
  assert.equal(replies.at(-1),'Задание принято.');assert.equal(requests,0);
  f.controls.id='intent-005';
  await call.text('Что нового?');
  assert.equal(requests,1);
  const jobs=await f.keys();assert.equal(jobs.length,1);
  assert.equal(await f.executor.status(jobs[0]),'running');
  call.end('closed');
  const before=replies.length;
  await f.executor.finish(jobs[0],'completed');
  assert.equal(replies.length,before);
  f.controls.id='intent-001';
  assert.equal(await f.connect(f.restart()).ask(status),'Отчёт готов. Проверка завершена.');
});
