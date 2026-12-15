import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { setTimeout as wait } from 'node:timers/promises';
import { WebSocket } from 'ws';
import { bindCallMemory, type WriteOutcome } from '../src/call-memory.ts';
import { readConfig } from '../src/config.ts';
import { createVoiceServer } from '../src/index.ts';
import { formalAddressRequest, openMemorySession } from '../src/memory-client.ts';
import { MemoryJournal } from '../src/memory-journal.ts';
import type { ProductAdmission } from '../src/product-access.ts';
import { fixtureEndpoint } from './integration-test-credentials.ts';

const fixture=process.env.VOICE_PROFILE_LIVE_FIXTURE;
const project=decodeURIComponent(new URL('../../../projects/voice-integration-pilot/project.json',import.meta.url).pathname);
function identity():ProductAdmission{
  return {signal:new AbortController().signal,current:()=>true,scope:{applicationId:'voice-pilot',tenantId:'pilot',
    recipientId:'device',subjectId:'alice',contactId:'contact',channelId:'web',audience:['device'],
    personaIds:['liora','tatiana'],actions:['call','memory.manage'],revision:'one',expiresAt:Date.now()+60_000}};
}

test('explicit formal address is a narrow instruction, never a quoted example or negation',()=>{
  assert.ok(formalAddressRequest('Обращайся ко мне на «вы», пожалуйста.'));
  assert.ok(formalAddressRequest('Пожалуйста, обращайтесь ко мне на вы.'));
  for(const other of ['Не обращайся ко мне на вы','Она сказала обращайся ко мне на вы','На вы?','обращайся ко мне на вы или на ты'])
    assert.equal(formalAddressRequest(other),false);
  const a=identity();a.scope.subjectId=null;
  let calls=0;
  assert.equal(bindCallMemory(()=>{calls++;return null;},a,'anna','call'),undefined);
  assert.equal(calls,0);
});

async function until(check:()=>boolean){
  for(let n=0;n<200;n++){if(check())return;await wait(25);}
  throw new Error('Timed out waiting for the protected call');
}

test('protected WebSocket persists verified final input and a source-backed address preference, not guesses',
  {skip:!fixture,timeout:25_000},async t=>{
  const data=JSON.parse(await readFile(fixture!,'utf8'));
  const endpoint=fixtureEndpoint('http://127.0.0.1:'+data.ports.memory+'/v1',['memory'],undefined,3000);
  const journal=await MemoryJournal.open(await mkdtemp(join(tmpdir(),'voice-call-')));
  const admission=identity(),results:WriteOutcome[]=[],inputs:string[]=[];
  const contact={characterId:'anna',relationId:'relation-anna',clientSession:'private-'+Date.now(),
    channelId:'web',audience:'private' as const,sceneId:null,branchId:'main'};
  let attest=true;
  const binding={endpoint,journal,contact,write:true,verifiedAuthor:()=>attest?'alice':null,
    report:(event:WriteOutcome)=>results.push(event)};
  const api=createVoiceServer(readConfig({VOICE_PROJECT_CONFIG:project,VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',
    XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key',WAITING_PHRASES_MODE:'off'}),undefined,{
    productAuthority:{resolve:async()=>admission},memory:()=>binding,
    callDependencies:{llm:{async chat(messages){
      inputs.push(messages.at(-1)!.content);return {role:'assistant',content:'Хорошо.'};
    }}},
  });
  t.after(async()=>{await api.close();await journal.close();});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const addr=api.server.address();assert.ok(addr&&typeof addr==='object');
  const ws=new WebSocket('ws://127.0.0.1:'+addr.port+'/ws',{origin:'http://127.0.0.1:4317'});
  const replies:string[]=[];
  ws.on('message',raw=>{const event=JSON.parse(raw.toString());if(event.type==='transcript'&&event.role==='assistant')replies.push(event.text);});
  await once(ws,'open');
  ws.send(JSON.stringify({type:'start',mode:'text',sampleRate:24000,personaId:'liora',protectedModeV1:1}));
  await until(()=>replies.length>0);
  const request='Обращайся ко мне на вы.';
  ws.send(JSON.stringify({type:'text',text:request}));
  await until(()=>results.length>0&&inputs.length>0);
  assert.deepEqual(inputs,[request]);
  assert.equal(results[0].status,'complete');
  const session=await openMemorySession(endpoint,admission,contact,'verify-'+Date.now());
  assert.equal(session.lastSeq,1);
  attest=false;await wait(220);
  ws.send(JSON.stringify({type:'text',text:'Неизвестный автор'}));
  await until(()=>results.length>1);
  assert.equal(results[1].status,'skipped');
  const direct=bindCallMemory(()=>binding,admission,'anna','direct')!;
  attest=true;
  for(const speaker of ['guest','unknown'] as const)direct.input({turnId:3,speaker,modality:'voice'},'Гость');
  assert.deepEqual(results.slice(2).map(item=>item.status),['skipped','skipped']);
  ws.close();await once(ws,'close');
  await journal.revoke(endpoint,admission,session,results[0].group!);
  assert.equal((await journal.status(admission,session,results[0].group!)).status,'revoked');
});

test('protected browser sends independent rendered and played acknowledgements to Memory v1',
  {skip:!fixture||!process.env.PLAYWRIGHT_PATH,timeout:40_000},async t=>{
  const data=JSON.parse(await readFile(fixture!,'utf8'));
  const endpoint=fixtureEndpoint('http://127.0.0.1:'+data.ports.memory+'/v1',['memory'],undefined,3000);
  const journal=await MemoryJournal.open(await mkdtemp(join(tmpdir(),'voice-browser-')));
  const admission=identity(),results:WriteOutcome[]=[],history:string[][]=[];
  const contact={characterId:'anna',relationId:'relation-anna',clientSession:'delivery-'+Date.now(),
    channelId:'web',audience:'private' as const,sceneId:null,branchId:'main'};
  const config=readConfig({VOICE_PROJECT_CONFIG:project,OPENROUTER_API_KEY:'test-key',JEV_MODE:'active',VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',
    XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key',WAITING_PHRASES_MODE:'off'});
  const api=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fake',error:null},{
    staticRoot:decodeURIComponent(new URL('../../../apps/voice-web/dist',import.meta.url).pathname),
    productAuthority:{resolve:async()=>admission},
    memory:()=>({endpoint,journal,contact,write:true,outputAgent:'app',verifiedAuthor:()=>'alice',
      report:event=>results.push(event)}),
    callDependencies:{
      voice:async()=>({sendAudio(){},mute(){},close(){}}),
      decision:async(_key,context)=>({type:'choice',choice:action==='jev'?
        context.candidates?.find(c=>(c.intent??'verbal')==='verbal')?.id??'quiet':'quiet',confidence:1,suitability:1,cost:undefined}),
      llm:{async chat(messages,_tools,signal){
        if(action==='jev')await new Promise<void>(resolve=>signal.addEventListener('abort',()=>resolve(),{once:true}));
        history.push(messages.map(message=>message.content));
        return {role:'assistant',content:action==='long'?'Первая. Вторая. Третья.':'Всё понятно.'};
      }},
      speech:async options=>{
        let text='';
        return {append(chunk:string){text+=chunk;},async finish(){
          if(text==='Всё понятно.'&&action==='failed')throw new Error('test synthesis unavailable');
          const parts=text.startsWith('Первая.')?text.split(' '):[text];
          for(const [segmentId,part] of parts.entries()){
            const pcm=Buffer.alloc(segmentId===2?96_000:4800,1).toString('base64');
            await options.onAudio({pcm,sampleRate:24000,segmentId,text:part});
            options.onSegmentEnd(segmentId,part);
          }
        },done:Promise.resolve(),close(){}};
      },
    },
  });
  let action='text';
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const addr=api.server.address();assert.ok(addr&&typeof addr==='object');
  config.PORT=addr.port;
  t.after(async()=>{await api.close();await journal.close();});
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio','--autoplay-policy=no-user-gesture-required']});
  t.after(()=>browser.close());
  const page=await browser.newPage();
  page.setDefaultTimeout(5000);
  await page.addInitScript(()=>{navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;});
  const events:{type:string;segmentId:number;text?:string}[]=[];
  page.on('websocket',(socket:{on:(name:string,handler:(data:{payload:string})=>void)=>void})=>
    socket.on('framesent',({payload})=>{if(typeof payload==='string')events.push(JSON.parse(payload));}));
  const click=(name:string)=>page.getByRole('button',{name,exact:true}).click();
  async function send(text:string){
    await page.getByRole('textbox',{name:'Сообщение'}).fill(text);
    await click('Отправить');
  }
  async function check(n:number,expected:number){
    await until(()=>results.filter(item=>item.kind==='delivery').length===n);
    assert.ok(results.every(item=>item.status==='complete'),JSON.stringify(results.map(item=>[item.kind,item.status])));
    const session=await openMemorySession(endpoint,admission,contact,'verify-'+n+'-'+Date.now());
    assert.equal(session.lastSeq,expected);
  }
  await page.goto('http://127.0.0.1:'+addr.port+'/');
  await click('Написать');await send('Текстовый вопрос.');
  await until(()=>events.some(e=>e.type==='shown'));
  await check(1,4);await click('Завершить');
  action='long';events.length=0;
  await click('Начать разговор');await click('Ввод текста');await send('Несколько предложений.');
  await until(()=>events.some(e=>e.type==='played'&&e.segmentId===1)&&events.some(e=>e.type==='shown'));
  action='normal';events.length=0;
  await send('Продолжай.');
  await until(()=>history.length===3);
  assert.ok(history[2].some(s=>s.includes('Первая. Вторая.')&&!s.includes('Третья.')));
  assert.ok(!history[2].some(s=>s.includes('Третья.')));
  await until(()=>events.some(e=>e.type==='played'&&e.text==='Всё понятно.')&&events.some(e=>e.type==='shown'));
  await check(3,14);await click('Завершить');
  action='failed';events.length=0;
  await click('Начать разговор');await click('Ввод текста');await send('Проверка синтеза.');
  await check(4,17);
  await click('Завершить');
  action='jev';events.length=0;
  await click('Начать разговор');await click('Ввод текста');await send('Расскажи мне интересную историю.');
  await until(()=>events.some(e=>e.type==='played'&&e.segmentId===-1));
  await page.close();
  await check(5,21);
});

test('two calls share a verified pair across voices, never across characters or a lost source',
  {skip:!fixture,timeout:30_000},async t=>{
  const data=JSON.parse(await readFile(fixture!,'utf8'));
  const endpoint=fixtureEndpoint('http://127.0.0.1:'+data.ports.memory+'/v1',['memory'],undefined,3000);
  const journal=await MemoryJournal.open(await mkdtemp(join(tmpdir(),'voice-pair-')));
  const admission=identity(),results:WriteOutcome[]=[],inputs:{system:string;text:string}[]=[];
  admission.scope.personaIds.push('companion');
  let read=false,write=true;
  const contact=(id:string)=>({characterId:id,relationId:'relation-'+id,clientSession:'pair-'+id+'-'+run,
    channelId:'web',audience:'private' as const,sceneId:null,branchId:'main'});
  const run=Date.now();
  const api=createVoiceServer(readConfig({VOICE_PROJECT_CONFIG:project,VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',
    XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key',OPENROUTER_API_KEY:'test-key',WAITING_PHRASES_MODE:'off'}),undefined,{
    productAuthority:{resolve:async()=>admission},
    memory:(_scope,character)=>({endpoint,journal,contact:contact(character),write,
      read:read?{profileIntegration:false,mode:'address',recall:true}:undefined,verifiedAuthor:()=>'alice',report:event=>results.push(event)}),
    callDependencies:{llm:{async chat(messages){
      inputs.push({system:messages[0].content,text:messages.at(-1)!.content});return {role:'assistant',content:'Ответ.'};
    }}},
  });
  t.after(async()=>{await api.close();await journal.close();});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const addr=api.server.address();assert.ok(addr&&typeof addr==='object');
  async function ask(personaId:string,text:string){
    const ws=new WebSocket('ws://127.0.0.1:'+(addr as {port:number}).port+'/ws',{origin:'http://127.0.0.1:4317'});
    const replies:string[]=[];
    ws.on('message',raw=>{const event=JSON.parse(raw.toString());if(event.type==='transcript'&&event.role==='assistant')replies.push(event.text);});
    await once(ws,'open');
    try{
      ws.send(JSON.stringify({type:'start',mode:'text',sampleRate:24000,personaId,protectedModeV1:1}));
      await until(()=>replies.length>0);
      ws.send(JSON.stringify({type:'text',text}));
      await until(()=>replies.length>1);
      return replies.at(-1);
    }finally{ws.close();await once(ws,'close');}
  }
  await ask('liora','Обращайся ко мне на вы.');
  await until(()=>results.length===1);
  assert.equal(results[0].status,'complete');
  const session=await openMemorySession(endpoint,admission,contact('anna'),'verify-'+run);
  try{
    read=true;write=false;
    const formal=/Обращайся к собеседнику на «вы»/;
    await ask('tatiana','Расскажи о море.');
    assert.match(inputs.at(-1)!.system,formal);
    await ask('companion','Расскажи о море.');
    assert.doesNotMatch(inputs.at(-1)!.system,formal);
    read=false;
    await ask('tatiana','Расскажи о море.');
    assert.doesNotMatch(inputs.at(-1)!.system,formal);
    assert.equal(results.length,1);
    read=true;write=true;
    await ask('tatiana','Снова про море.');
    assert.match(inputs.at(-1)!.system,formal);
    await until(()=>results.length===2);
    assert.equal(results[1].status,'complete');
    write=false;
    const before=inputs.length;
    assert.equal(await ask('liora','Помнишь, что я говорил в прошлом звонке про море?'),'В прошлом разговоре прозвучало «Снова про море.»');
    assert.equal(inputs.length,before);
    assert.doesNotMatch((await ask('companion','Помнишь, что я говорил в прошлом звонке про море?'))!,/Снова про море/);
    await journal.revoke(endpoint,admission,session,results[1].group!);
    assert.doesNotMatch((await ask('liora','Помнишь, что я говорил в прошлом звонке про море?'))!,/Снова про море/);
    assert.equal(await ask('tatiana','Помнишь, как мы договорились обращаться?'),'Мы договорились обращаться на «вы».');
  }finally{await journal.revoke(endpoint,admission,session,results[0].group!);}
  await ask('tatiana','Расскажи о море.');
  assert.doesNotMatch(inputs.at(-1)!.system,/Обращайся к собеседнику на «вы»/);
  assert.match((await ask('tatiana','Помнишь, как мы договорились обращаться?'))!,/не могу проверить/);
});
