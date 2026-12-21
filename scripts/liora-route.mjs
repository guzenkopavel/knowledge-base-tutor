// Run after npm run build with PLAYWRIGHT_PATH set to the Playwright module.
// Real browser, voice service and approved clips. No cloud requests or microphone.
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createRequire} from 'node:module';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {createVoiceServer} from '../services/voice-api/src/index.ts';
import {readConfig} from '../services/voice-api/src/config.ts';
import {openSpeech} from '../services/voice-api/src/providers/grok-tts.ts';
import {decideReaction} from '../services/voice-api/src/providers/jev.ts';

// Opt-in only. This writes synthetic conversations to an isolated local Memory v1 fixture.
const personalControl=process.argv.includes('--personal-control');
const personal=process.argv.includes('--personal-fixture')||personalControl;
const legacyMemory=process.argv.includes('--memory-fixture');
const integrated=legacyMemory||personal;
assert.ok(!(personal&&legacyMemory),'Select one Memory fixture');
// Account timing uses synthetic accounts and a private, disposable local store.
const authenticated=process.argv.includes('--accounts-fixture');
// Measure an existing conversation while other users register and passwords are hashed.
const registrationLoad=process.argv.includes('--registration-load');
assert.ok(!registrationLoad||authenticated,'Use --registration-load with --accounts-fixture');
assert.ok(!(integrated&&authenticated),'Run account and Memory fixtures separately');
const dialogue=process.argv.includes('--verify-dialogue');
const flow=process.argv.includes('--verify-flow');
if(flow)assert.ok(!integrated,'Run --verify-flow without Memory writes');
const verifyAddress=dialogue||process.argv.includes('--verify-address');
const mixed=process.argv.includes('--mixed');
const ordinaryLatency=process.argv.includes('--ordinary-latency');
if(ordinaryLatency)assert.ok(personal&&!mixed&&!verifyAddress,'Use with a personal fixture only');
if(verifyAddress)assert.ok(integrated,'Use only with --memory-fixture');
if(verifyAddress)assert.ok(!personal,'Run the legacy address check separately');
assert.ok(!(verifyAddress&&mixed),'Run --verify-address separately from --mixed');
async function openFixture(lines){
  const {ports}=JSON.parse(await readFile(process.env.VOICE_PROFILE_LIVE_FIXTURE,'utf8'));
  assert.ok(Number.isInteger(ports.memory)&&ports.memory>0&&ports.memory<65536);
  const {MemoryJournal}=await import('../services/voice-api/src/memory-journal.ts');
  const {fixtureEndpoint}=await import('../services/voice-api/tests/integration-test-credentials.ts');
  const directory=await mkdtemp(join(tmpdir(),'voice-protected-'));
  const journal=await MemoryJournal.open(directory);
  const endpoint=fixtureEndpoint('http://127.0.0.1:'+ports.memory+'/v1',['memory'],undefined,3000);
  const receipts=[];
  const admission={signal:new AbortController().signal,current:()=>true,scope:{applicationId:'voice-pilot',tenantId:'pilot',
    recipientId:'device',subjectId:'alice',contactId:'contact',channelId:'web',audience:['device'],
    personaIds:['liora','tatiana'],actions:['call','diagnostics'],revision:'one',expiresAt:Date.now()+120000}};
  let cleanup;
  if(verifyAddress){
    const {openMemorySession}=await import('../services/voice-api/src/memory-client.ts');
    const manager={...admission,scope:{...admission.scope,actions:['call','memory.manage']}};
    const id='address-'+crypto.randomUUID();
    const session=await openMemorySession(endpoint,manager,{characterId:'anna',relationId:'relation-anna',
      clientSession:id,channelId:'web',audience:'private',sceneId:null,branchId:'main'},id);
    const {group}=await journal.reserve(manager,session,{callId:id,turnId:'one',sourceId:'request',sourceRevision:1,
      at:new Date().toISOString(),modality:'text',text:'Обращайся ко мне на вы.'});
    cleanup=()=>journal.revoke(endpoint,manager,session,group);
    try{await journal.flush(endpoint,manager,session,group);}
    catch(error){try{await cleanup();}finally{await journal.close();}throw error;}
  }
  return {
    options:{productAuthority:{resolve:async()=>admission},
      memory:(_,characterId,callId)=>({endpoint,journal,contact:{characterId,relationId:'relation-anna',
        clientSession:'t10-'+callId,channelId:'web',audience:'private',sceneId:null,branchId:'main'},
        write:true,outputAgent:'app',read:{profileIntegration:false,mode:'address',recall:true},verifiedAuthor:()=>'alice',
        report:event=>receipts.push(event)})},
    async finish(check){
      try{
        if(!check)return;
        const expected=2*lines*cases.length;
        for(let i=0;i<200&&receipts.length<expected;i++)await delay(25);
        assert.equal(receipts.length,expected);
        assert.equal(new Set(receipts.map(r=>r.group)).size,expected);
        assert.ok(receipts.every(r=>r.status==='complete'));
        console.error('Memory groups confirmed:',expected);
      }finally{
        try{await cleanup?.();}finally{await journal.close();}
        await rm(directory,{recursive:true,force:true});
      }
    }
  };
}

// Test-only adapter through the protected product boundary. The public personal
// flag remains disabled until its whole pipeline and acceptance checks pass.
async function openPersonalFixture(lines){
  const {memoryPort,profilePort}=JSON.parse(await readFile(process.env.PERSONAL_PROVISION_FIXTURE,'utf8'));
  for(const port of [memoryPort,profilePort])assert.ok(Number.isInteger(port)&&port>0&&port<65536);
  const memory=`http://127.0.0.1:${memoryPort}/v1`,profile=`http://127.0.0.1:${profilePort}/v1`;
  const {createLocalIntegrationCredentialAuthority}=await import('../services/voice-api/src/integration-credentials.ts');
  const {Accounts}=await import('../services/voice-api/src/accounts.ts');
  const {MemoryJournal}=await import('../services/voice-api/src/memory-journal.ts');
  const {createPersonalMemoryPolicy}=await import('../services/voice-api/src/personal-memory-policy.ts');
  const {createPersonalProfilePolicy}=await import('../services/voice-api/src/personal-profile-policy.ts');
  const {personalAccountAuthor}=await import('../services/voice-api/src/personal-account-author.ts');
  const credentials=[['memory',memory,'synthetic-memory-provision'],['memory',memory,'synthetic-memory-runtime'],
    ['user-profile',profile,'synthetic-profile-provision'],['user-profile',profile,'synthetic-profile-reader']];
  const credentialAuthority=createLocalIntegrationCredentialAuthority(credentials.map(([service,baseUrl,token])=>({
    applicationId:'voice-web',service,baseUrl,tokenSha256:createHash('sha256').update(token).digest('hex')})));
  const endpoint=(baseUrl,token)=>({applicationId:'voice-web',baseUrl,token,credentialAuthority,timeoutMs:3000});
  const directory=await mkdtemp(join(tmpdir(),'voice-personal-route-'));
  const accounts=await Accounts.open(join(directory,'accounts'),['liora']);
  const journal=personalControl?undefined:await MemoryJournal.open(join(directory,'journal'));
  const fakeRequest={headers:{},socket:{remoteAddress:'127.0.0.1'}};
  const cookies=[];
  for(let i=0;i<lines;i++)cookies.push((await accounts.register('route-'+randomUUID().slice(0,8),
    'synthetic-personal-benchmark-password',fakeRequest)).token);
  const receipts=[];
  const memoryPolicy=personalControl?undefined:createPersonalMemoryPolicy({
    endpoints:{memory:endpoint(memory,'synthetic-memory-provision'),profile:endpoint(profile,'synthetic-profile-provision')},
    memory:endpoint(memory,'synthetic-memory-runtime'),journal,characters:['anna'],outputAgent:'app',
    stories:process.argv.includes('--stories'),followup:process.argv.includes('--stories'),
    verifiedAuthor:personalAccountAuthor,report:event=>receipts.push(event),
  });
  const profilePolicy=personalControl?undefined:createPersonalProfilePolicy({endpoint:endpoint(profile,'synthetic-profile-reader'),
    characters:['anna'],dictionaryRevision:1});
  return {
    options:{productAuthority:accounts,memory:memoryPolicy,sources:profilePolicy},cookies,
    async finish(check){
      try{
        if(check&&!personalControl){
          const expected=2*lines*cases.length;
          for(let i=0;i<400&&receipts.length<expected;i++)await delay(25);
          assert.equal(receipts.length,expected);
          assert.ok(receipts.every(r=>r.status==='complete'));
          console.error('Personal memory groups confirmed:',expected);
        }
      }finally{
        await accounts.close();await journal?.close();await rm(directory,{recursive:true,force:true});
      }
    },
  };
}

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio','--autoplay-policy=no-user-gesture-required']});
const accountDirectory=authenticated?await mkdtemp(join(tmpdir(),'voice-route-accounts-')):undefined;
const config=readConfig({
  PORT:'4351',VOICE_PROJECT_CONFIG:personal?'projects/voice-personal/project.json':legacyMemory?'projects/voice-integration-pilot/project.json':'projects/voice-demo/project.json',XAI_API_KEY:'local',MISTRAL_API_KEY:'local',
  STT_PROVIDER:'grok',TTS_PROVIDER:'grok',GROK_TTS_MAX_CONCURRENT:'4',
  LLM_PROVIDER:'openrouter',OPENROUTER_LLM_MODEL:'z-ai/glm-5.3-flash',OPENROUTER_API_KEY:'local',
  VOICE_TALKER_MODE:'off',VOICE_LIORA_RESPONSIVE:'1',
  JEV_MODE:'active',VOICE_JEV_CONTEXT:'1',VOICE_JEV_DELAYED_ACK:'1',VOICE_JEV_TIMING:'shadow',
  VOICE_EXPRESSION_MODE:'pilot',GLM_VOICE_OUTPUT:'stream',
  ...(authenticated?{VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:accountDirectory}:{}),
});
// Compare the same ordinary questions with a fixed first token and no filler clip.
// Keep each call short enough to retain diagnostics for every turn.
const ordinaryQuestions=['Какую книгу выбрать на выходные?', 'Почему чай иногда бывает горьким?',
  'Почему после дождя иногда появляется радуга?'];
const cases=ordinaryLatency?Array.from({length:12},(_,i)=>({
  text:ordinaryQuestions[i%ordinaryQuestions.length],ms:250,
})):flow?[
  {text:'Привет, как твой день?',ms:1400},
  {text:'Что значит слово «пилот»?',ms:2400,choice:'new',play:true},
  {text:'Дай определение и приведи пример.',ms:420,readDelay:1320,decision:'time_gap'},
  {text:'Приведи ещё один пример.',ms:420,readDelay:40,decision:'time_gap'},
  {text:'Мне нравится этот вариант.',ms:2050,choice:'first',brief:true,play:true,gap:true},
]:dialogue?[
  {text:'Что у вас нового?',ms:1400},
  {text:'Помнишь, что я только что спросил?',ms:480,current:true},
  {text:'Сравни поезд и самолёт по времени.',ms:2400,choice:'new',play:true},
  {text:'Подскажи, как это работает?',ms:510,probe:true},
]:mixed?[
  {text:'Привет как твои дела?',simple:true,ms:1400},
  {text:'Hey, can you hear me?',simple:true,ms:500},
  {text:'Объясни что значит rolling update в API.',ms:410},
]:verifyAddress?[
  {text:'Сравни поезд и самолёт по времени.',ms:420},
  {text:'Объясни что значит rolling update в API.',ms:410},
  {text:'Compare train and plane travel times.',ms:400},
]:[
  {text:'Привет как твои дела?',simple:true,ms:1400},
  {text:'Ну ладно, хорошо, не буду.',simple:true,ms:1400},
  {text:'Hey, can you hear me?',simple:true,ms:500},
  {text:'Сравни поезд и самолёт по времени.',ms:410,choice:'first',decision:'main_ready'},
  {text:'Сравни поезд и самолёт по времени.',ms:2400,choice:'compare',play:true},
  {text:'Объясни почему меняется время в пути.',ms:330,decision:'time_gap'},
  {text:'Да, да, да, расскажи мне про пинг-понг.',ms:2450,choice:'first',play:true,gap:true},
  {text:'Compare train and plane travel times.',ms:1000,decision:'time_gap'},
];
async function run(lines){
  const inputs=[];
  const fixture=personal?await openPersonalFixture(lines):legacyMemory?await openFixture(lines):undefined;
  const accounts=authenticated?await (await import('../services/voice-api/src/accounts.ts')).Accounts.open(accountDirectory,['liora']):undefined;
  let scenario,formalPrompts=0,verified=false;
  const service=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fixture',error:null},{
    ...fixture?.options,
    accounts,
    staticRoot:'apps/voice-web/dist',callDependencies:{
      voice:async input=>{
        let samples=0,seq=0;
        inputs.push((utteranceId,text)=>{
          const send=fields=>input.onEvent({v:3,seq:++seq,callId:input.callId,utteranceId,audioMs:Math.round(samples/24),...fields});
          send({type:'vad',phase:'start'});send({type:'vad',phase:'stop'});
          send({type:'transcript',text,stable:true,confidence:null,startMs:0,endMs:1500});
          send({type:'endpoint',text,reason:'smart_turn'});
          if(scenario.probe){
            const next=utteranceId+1,start=Math.max(1000,Math.round(samples/24)+260);
            setTimeout(()=>{
              send({utteranceId:next,type:'vad',phase:'start',audioMs:start});
              send({utteranceId:next,type:'transcript',text:'Стой, подожди',stable:true,confidence:null,
                startMs:start-250,endMs:start-12,audioMs:start+280});
            },255);
            setTimeout(()=>{
              send({utteranceId:next,type:'vad',phase:'stop',audioMs:start+500});
              send({utteranceId:next,type:'empty_turn',audioMs:start+500});
            },920);
          }
        });
        return {version:3,sendAudio(buf){samples+=buf.length/2;},mute(){},close(){}};
      },
      talkerReply:async()=>assert.fail('Liora must never call a second answer model'),
      llm:{chat:async (messages,_tools,signal,onText,options)=>{
        const test=scenario;
        assert.ok(messages[0].content.includes('4–8 words'));
        assert.equal(messages.at(-1).content,test.text);
        if(verifyAddress){
          assert.match(messages[0].content,/Обращайся к собеседнику на «вы»/);
          if(test.current){
            assert.match(messages[0].content,/этого звонка/);
            assert.ok(messages.some(m=>m.content===cases[0].text));
          }
          formalPrompts++;
        }
        await delay(55,undefined,{signal});
        options.onHeaders(200);options.onProvider('Wafer');
        await delay(test.ms-85,undefined,{signal});
        const header='[[voice:warm]]\n';
        onText(header);
        await delay(30,undefined,{signal});
        const content=test.readDelay?'Проверим скорость ответа. Вторая часть ответа.':'Проверим скорость ответа.';
        onText(content);return {role:'assistant',content:header+content};
      }},
      decision:async (key,context,signal)=>decideReaction(key,context,signal,async(_url,init)=>{
        const {criteria}=JSON.parse(init.body).questions.reaction;
        const offered=Object.keys(criteria).filter(c=>c!=='quiet');
        const choice=scenario.choice==='compare'?context.candidates.find(c=>c.cue==='compare'&&c.recording.durationMs<=1400)?.id:
          scenario.choice==='new'?offered.find(id=>/^r\d+-ru$/.test(id)):
          scenario.choice==='first'?offered[0]:scenario.choice??'quiet';
        if(dialogue){
          assert.equal(context.previousAssistant,'');
          assert.ok(!context.candidates.some(c=>c.recording.address==='familiar'));
        }
        assert.ok(choice in criteria);
        await delay(80,undefined,{signal});
        return Response.json({answers:{reaction:{type:'choice',choice,confidence:scenario.brief ? .34 : .68},suitable:{type:'noul',noul:scenario.brief ? .58 : .88}}});
      }),
      speech:async options=>openSpeech({...options,quota:{group:'test:grok',maxConcurrent:4}},
        {language:'auto',speed:1.05,optimize_streaming_latency:1},async(_url,init)=>{
          await delay(50);
          if(scenario?.readDelay&&JSON.parse(init.body).text.includes('Вторая часть')){
            const ms=scenario.readDelay;
            return new Response(new ReadableStream({async start(c){
              c.enqueue(Buffer.alloc(9600));await delay(ms);c.enqueue(Buffer.alloc(9600));c.close();
            }}),{headers:{'content-type':'audio/pcm;rate=24000'}});
          }
          return new Response(Buffer.alloc(9600),{headers:{'content-type':'audio/pcm;rate=24000'}});
        }),
    }
  });
  const pages=await Promise.all(Array.from({length:lines},()=>browser.newPage()));
  try{
    service.server.listen(config.PORT,'127.0.0.1');await once(service.server,'listening');
    const url='http://127.0.0.1:'+service.server.address().port;
    const wait=(page,n)=>page.waitForFunction(k=>window.done===k&&window.phase==='listening',n,{timeout:8000});
    await Promise.all(pages.map(async (page,index)=>{
      if(personal)await page.context().addCookies([{name:'voice_session',value:fixture.cookies[index],url}]);
      await page.addInitScript(()=>{
        navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;
        window.done=0;
        window.WebSocket=class extends WebSocket{
          constructor(...args){super(...args);this.addEventListener('message',e=>{
            const m=JSON.parse(e.data);
            if(m.type==='call_info')window.call=m.callId;
            if(m.type==='state')window.phase=m.state;
          });}
          send(data){if(typeof data==='string'&&JSON.parse(data).type==='playback_done')window.done++;super.send(data);}
        };
      });
      await page.goto(url);
    }));
    if(authenticated){
      // Registration is outside the measurement and sequential to respect hashing limits.
      for(const [index,page] of pages.entries()){
        await page.getByRole('button',{name:'Создать аккаунт'}).click();
        await page.getByLabel('Логин').fill(`benchmark-${lines}-${index}`);
        await page.getByLabel('Пароль').fill('synthetic-benchmark-password');
        await page.getByRole('button',{name:'Создать аккаунт',exact:true}).click();
        await page.locator('.account-bar').getByText(`benchmark-${lines}-${index}`).waitFor();
      }
    }
    await Promise.all(pages.map(async page=>{
      await page.getByRole('button',{name:'Настройки'}).click();
      await page.locator('#persona').selectOption('liora');
      await page.getByRole('button',{name:'Закрыть настройки'}).click();
      await page.getByRole('button',{name:'Начать разговор'}).click();
      await wait(page,1);
    }));
    assert.equal(inputs.length,lines);
    for(const [i,test] of cases.entries()){
      scenario=test;
      if(test.gap)await delay(8100);
      const registrations=registrationLoad?Array.from({length:2},(_,j)=>fetch(url+'/api/auth/register',{
        method:'POST',headers:{origin:url,'content-type':'application/json'},
        body:JSON.stringify({login:`load-${lines}-${i}-${j}`,password:'synthetic-load-password'}),
      })):[];
      // Let both requests enter the bounded hashing worker before the synthetic utterance.
      if(registrationLoad)await delay(60);
      for(const send of inputs)send(i+1,test.text);
      await Promise.all(pages.map(async (page,line)=>{
        await wait(page,i+2);
        const id=await page.evaluate(()=>window.call);
        const data=await (await page.request.get(url+'/api/diagnostics/'+id)).json();
        assert.equal(data.models.voice,'liora');
        const r=data.turnsV1.turns[i];
        const route=data.answerEvents.find(e=>e.event==='talker.route'&&e.detail.turnId===r.turnId).detail;
        const played=r.clips.find(c=>c.id===r.selection);
        const context=data.events.find(e=>e.event==='context.ready'&&e.detail.turnId===r.turnId)?.detail;
        if(integrated&&!personalControl){
          assert.equal(r.contextMs,context?.durationMs);
          assert.equal(r.contextRoute,test.current?'current':context?.simple?'simple':'context');
          assert.equal(r.talkerRoute,'reasoner');
          assert.equal(context?.degraded,false,'Unverified preference at turn '+r.turnId);
          assert.equal(context.simple,!!test.simple,'Unexpected context route at turn '+r.turnId);
        }
        if(integrated||process.argv.includes('--jsonl')){
          console.log(JSON.stringify({lines,line:line+1,case:i+1,reason:r.talkerReason,degraded:context?.degraded,
            simple:context?.simple,contextMs:context?.durationMs,route:r.route,outcome:r.outcome,decision:r.decision,selection:r.selection,
            clipMs:played?.ms??null,clipPlayed:r.clipPlayed,firstAudioMs:r.firstAudioMs,contentMs:r.contentMs,
            pcmToSendMs:r.pcmToSendMs,waitClipMs:r.waitClipMs,waitSpeechMs:r.waitSpeechMs,pauses:r.pauses,resumes:r.resumes,
            gapMs:r.gapMs,maxReadGapMs:r.maxReadGapMs,maxIntraSegmentGapMs:r.maxIntraSegmentGapMs,
            behindClipMs:r.behindClipMs,requests:r.requests,synthesis:r.synthesis,basis:r.basis,missing:r.missing}));
        }else console.log(lines,i+1,route.reason,r.route,r.outcome,r.decision,r.selection,played?.ms,r.clipPlayed);
        assert.equal(r.outcome,'complete');
        assert.equal(r.talkerReason,'glm_only');
        if(flow){
          if(test.readDelay)assert.equal(r.synthesis,2);
          assert.equal(r.maxReadGapMs>=1200,test.readDelay===1320);
          assert.equal(r.maxIntraSegmentGapMs>500,test.readDelay===1320);
          if(test.readDelay!==1320)assert.equal(r.maxIntraSegmentGapMs,0);
        }
        assert.equal(r.load,lines);
        assert.equal(route.reason,(integrated||authenticated)?undefined:('glm_only'));
        assert.equal(data.models.talker,'off');
        assert.equal(r.route,'glm');
        assert.equal(r.clipPlayed,!!test.play);
        if(test.probe){
          assert.equal(r.pauses,1);assert.equal(r.resumes,1);
          assert.ok(r.waitSpeechMs>0&&r.pcmToSendMs>=r.waitSpeechMs-2);
        }
        if(test.choice==='new')assert.match(r.selection,/^r\d+-ru$/);
        if((verifyAddress||ordinaryLatency)&&!test.play)assert.ok(['no_match','main_ready','time_gap','quiet'].includes(r.decision),r.decision);
        else assert.equal(r.decision,test.decision??(test.play?'eligible':'quiet'));
        assert.ok(!data.answerEvents.some(e=>e.event==='talker.start'));
        if(test.brief){
          assert.ok(played.ms<=800);
          assert.equal(r.jevConfidence,.34);assert.equal(r.jevSuitability,.58);
          assert.equal(r.source,'jev');
        }else if(test.play)assert.ok(played.ms>800&&played.ms<=1400);
        assert.equal(r.requests,1);
        assert.equal(data.events.filter(e=>e.event==='playback.started'&&e.detail.turnId===r.turnId&&e.detail.segmentId===0).length,1);
        if(r.route==='glm'){
          const a=r.llmAttempts[0];assert.ok(a.firstContent>a.firstDelta&&a.firstDelta>=a.headers);
        }
      }));
      for(const response of await Promise.all(registrations))assert.equal(response.status,200,'Registration load failed');
    }
    if(verifyAddress)assert.equal(formalPrompts,cases.length*lines);
    verified=true;
  }finally{await Promise.all(pages.map(page=>page.close()));await service.close();await fixture?.finish(verified);}
}
try{await run(1);await run(3);}finally{
  await browser.close();
  if(accountDirectory)await rm(accountDirectory,{recursive:true,force:true});
}
