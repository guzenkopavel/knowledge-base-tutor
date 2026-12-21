import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import type { IncomingMessage } from 'node:http';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join,resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { setTimeout as wait } from 'node:timers/promises';
import { Accounts } from '../src/accounts.ts';
import { bindCallMemory,type WriteOutcome } from '../src/call-memory.ts';
import { readConfig } from '../src/config.ts';
import { createVoiceServer,prepareAccounts } from '../src/index.ts';
import { preparePersonalMemory } from '../src/personal-memory-runtime.ts';
import { createLocalIntegrationCredentialAuthority } from '../src/integration-credentials.ts';
import { MemoryJournal } from '../src/memory-journal.ts';
import { openMemorySession } from '../src/memory-client.ts';
import { personalAccountAuthor } from '../src/personal-account-author.ts';
import { createPersonalMemoryPolicy } from '../src/personal-memory-policy.ts';
import { personalContactFor,provisionPersonalContact,retryPersonalContact } from '../src/personal-memory-provision.ts';
import { createPersonalProfilePolicy } from '../src/personal-profile-policy.ts';
import { bindProductTurn } from '../src/product-turn.ts';

const fixture=process.env.PERSONAL_PROVISION_FIXTURE;
const hash=(token:string)=>createHash('sha256').update(token).digest('hex');

test('real Memory and Profile prepare distinct account contacts and allow narrow reads',
  {skip:!fixture,timeout:30_000},async t=>{
  const {memoryPort,profilePort}=JSON.parse(await readFile(fixture!,'utf8')) as {memoryPort:number;profilePort:number};
  const memory=`http://127.0.0.1:${memoryPort}/v1`,profile=`http://127.0.0.1:${profilePort}/v1`;
  const memoryToken='synthetic-memory-provision',profileToken='synthetic-profile-provision';
  const registry=createLocalIntegrationCredentialAuthority([
    {applicationId:'voice-web',service:'memory',baseUrl:memory,tokenSha256:hash(memoryToken)},
    {applicationId:'voice-web',service:'user-profile',baseUrl:profile,tokenSha256:hash(profileToken)},
    {applicationId:'voice-web',service:'user-profile',baseUrl:profile,tokenSha256:hash('synthetic-profile-reader')},
    {applicationId:'voice-web',service:'memory',baseUrl:memory,tokenSha256:hash('synthetic-memory-runtime')},
  ]);
  const endpoints={memory:{applicationId:'voice-web',baseUrl:memory,token:memoryToken,credentialAuthority:registry,timeoutMs:3000},
    profile:{applicationId:'voice-web',baseUrl:profile,token:profileToken,credentialAuthority:registry,timeoutMs:3000}};
  const directory=await mkdtemp(join(tmpdir(),'voice-personal-live-'));
  const accounts=await Accounts.open(directory,['liora','tatiana']);
  t.after(async()=>{await accounts.close();await rm(directory,{recursive:true,force:true});});
  const empty={headers:{},socket:{remoteAddress:'127.0.0.1'}} as IncomingMessage;
  const unique=randomUUID().slice(0,8),password='synthetic-live-password';
  const alice=await accounts.register('alice-'+unique,password,empty);
  const bob=await accounts.register('bob-'+unique,password,empty);
  const aliceSecond=await accounts.login('alice-'+unique,password,empty);
  const resolve=async(token:string)=>{
    const admission=await accounts.resolve({headers:{cookie:'voice_session='+token}} as IncomingMessage);
    assert.ok(admission);return admission;
  };
  const [a,b,a2]=await Promise.all([resolve(alice.token),resolve(bob.token),resolve(aliceSecond.token)]);
  const [first,parallel,other,character]=await Promise.all([
    provisionPersonalContact(endpoints,a,'anna'),provisionPersonalContact(endpoints,a2,'anna'),
    provisionPersonalContact(endpoints,b,'anna'),provisionPersonalContact(endpoints,a,'other'),
  ]);
  assert.equal(first.relationId,parallel.relationId);
  assert.notEqual(first.relationId,other.relationId);assert.notEqual(first.relationId,character.relationId);
  const carol=await accounts.register('carol-'+unique,password,empty),c=await resolve(carol.token);
  let memoryAttempts=0,profileAttempts=0,lostCommittedReply=false;
  const unreliable:typeof fetch=async(input,init)=>{
    const url=String(input);
    if(url.endsWith('/personal-projections')&&++profileAttempts===1)return new Response(null,{status:503});
    if(url.endsWith('/personal-contacts')){
      const attempt=++memoryAttempts,response=await fetch(input,init);
      if(attempt===1){assert.equal(response.status,200);await response.arrayBuffer();lostCommittedReply=true;
        throw new Error('Synthetic loss after commit');}
      return response;
    }
    return fetch(input,init);
  };
  const recovered=await retryPersonalContact(endpoints,c,'anna',undefined,unreliable);
  for(let n=0;n<200&&!lostCommittedReply;n++)await wait(25);
  assert.ok(lostCommittedReply&&memoryAttempts>=2&&profileAttempts>=2);
  assert.equal((await provisionPersonalContact(endpoints,c,'anna')).relationId,recovered.relationId);
  const post=async(url:string,token:string,body:unknown,key:string)=>fetch(url,{method:'POST',headers:{
    Authorization:'Bearer '+token,'Content-Type':'application/json','Idempotency-Key':key},body:JSON.stringify(body)});
  const opened=await post(memory+'/sessions','synthetic-memory-runtime',{
    client_session:'call.'+randomUUID(),select:{user:a.scope.subjectId,persona:'anna',channel:'web',audience:'private'}},'open.'+randomUUID());
  assert.equal(opened.status,200,await opened.clone().text());
  const session=await opened.json() as {session_id:string;scope:{user:string;relation:string};stamp:{version:number;policy_epoch:number;branch_rev:number}};
  assert.equal(session.scope.user,a.scope.subjectId);assert.equal(session.scope.relation,first.relationId);
  const address=await post(memory+'/sessions/'+session.session_id+'/personal-address-preference','synthetic-memory-runtime',{
    turn_id:'turn.1',min_version:session.stamp.version,policy_epoch:session.stamp.policy_epoch,
    branch_rev:session.stamp.branch_rev},'address.1');
  assert.equal(address.status,200,await address.clone().text());assert.equal((await address.json() as {address:unknown}).address,null);
  const now=new Date(Date.now()-100).toISOString();
  const view=await post(profile+'/users/'+a.scope.subjectId+'/views','synthetic-profile-reader',{
    read_id:'view.'+randomUUID(),scope:{tenant:'default',user:a.scope.subjectId,persona:'anna',relation:first.relationId,
      channel:'web',audience:'private',scene:null,branch:'main'},as_of:now,known_at:now,mode:'live'},'view.1');
  assert.equal(view.status,200,await view.clone().text());
  const viewData=await view.json() as {features:unknown[];dictionary_revision:number};assert.deepEqual(viewData.features,[]);

  // The product's single-participant condition is assumed in this fixture;
  // it is not biometric authentication of the physical speaker.
  const journalDirectory=await mkdtemp(join(tmpdir(),'voice-personal-journal-'));
  const journal=await MemoryJournal.open(journalDirectory);t.after(async()=>{
    await journal.close();await rm(journalDirectory,{recursive:true,force:true});
  });
  const outcomes:WriteOutcome[]=[];
  const policy=createPersonalMemoryPolicy({endpoints,journal,characters:['anna','other'],outputAgent:'app',
    memory:{applicationId:'voice-web',baseUrl:memory,token:'synthetic-memory-runtime',credentialAuthority:registry,timeoutMs:3000},
    verifiedAuthor:personalAccountAuthor,report:outcome=>outcomes.push(outcome)});
  const input={turnId:1,modality:'voice'} as const;
  const bound=bindCallMemory(policy,a,'anna','test.'+randomUUID())!;
  bound.input(input,'Обращайся ко мне на вы.');
  for(let n=0;n<200&&!outcomes.length;n++)await wait(25);
  assert.equal(outcomes[0]?.status,'complete',JSON.stringify(outcomes));
  const reader=bindCallMemory(policy,a2,'anna','test.'+randomUUID())!;
  const preference=await reader.preferences!(input,new AbortController().signal);
  assert.equal(preference.address,'formal');preference.dispose();
  const profilePolicy=createPersonalProfilePolicy({endpoint:{applicationId:'voice-web',baseUrl:profile,
    token:'synthetic-profile-reader',credentialAuthority:registry,timeoutMs:3000},characters:['anna','other'],
    dictionaryRevision:viewData.dictionary_revision});
  const productRead=bindProductTurn(a2,'anna','test.'+randomUUID(),reader,profilePolicy)!;
  const combined=await productRead({...input,turnId:2},'Сравни поезд и самолёт.',new AbortController().signal);
  assert.equal(combined.address,'formal',JSON.stringify(combined));assert.equal(combined.degraded,false);
  const explicit=await productRead({...input,turnId:3},'Обращайся ко мне на ты.',new AbortController().signal);
  assert.equal(explicit.address,'familiar');
  const otherReader=bindCallMemory(policy,b,'anna','test.'+randomUUID())!;
  const otherPreference=await otherReader.preferences!(input,new AbortController().signal);
  assert.equal(otherPreference.address,undefined);otherPreference.dispose();
  reader.input({turnId:2,modality:'voice',speaker:'guest'},'Секрет гостя');
  assert.equal(outcomes.at(-1)?.status,'skipped');
  await accounts.logout({headers:{cookie:'voice_session='+alice.token}} as IncomingMessage);
  await assert.rejects(provisionPersonalContact(endpoints,a,'anna'));
  assert.ok(a2.current());
});

test('normal password startup persists and recalls memory across signed-in browser calls',
  {skip:!fixture||!process.env.PLAYWRIGHT_PATH,timeout:45_000},async t=>{
  const {memoryPort,profilePort,followup}=JSON.parse(await readFile(fixture!,'utf8')) as {
    memoryPort:number;profilePort:number;followup?:boolean;
  };
  const directory=await mkdtemp(join(tmpdir(),'voice-personal-browser-live-'));
  let stop:(()=>Promise<void>)|undefined;
  t.after(async()=>{
    try {await stop?.();}
    finally {await rm(directory,{recursive:true,force:true});}
  });
  const root=fileURLToPath(new URL('../../../',import.meta.url));
  const environment={
    VOICE_PROJECT_CONFIG:resolve(root,'projects/voice-personal/project.json'),
    VOICE_ENGINE:'legacy',WAITING_PHRASES_MODE:'off',VOICE_AUTH_MODE:'password',
    VOICE_ACCOUNT_DIR:join(directory,'accounts'),VOICE_MEMORY_JOURNAL_DIR:join(directory,'journal'),
    VOICE_MEMORY_URL:`http://127.0.0.1:${memoryPort}/v1`,VOICE_PROFILE_URL:`http://127.0.0.1:${profilePort}/v1`,
    VOICE_MEMORY_PROVISION_TOKEN:'synthetic-memory-provision',VOICE_MEMORY_RUNTIME_TOKEN:'synthetic-memory-runtime',
    VOICE_PROFILE_PROVISION_TOKEN:'synthetic-profile-provision',VOICE_PROFILE_READ_TOKEN:'synthetic-profile-reader',
    VOICE_PROFILE_DICTIONARY_REVISION:'1',VOICE_MEMORY_OUTPUT_AGENT:'app',VOICE_PERSONAL_TIMEZONE:'UTC',
    VOICE_PERSONAL_FOLLOWUP:followup?'1':'0',
  };
  const prompts:{role:string;content:string}[][]=[];
  const forText=(text:string)=>prompts.find(messages=>messages.at(-1)?.content===text);
  let serverAccounts:Accounts|undefined;
  let base:string;
  async function start(enabled:boolean){
    await stop?.();
    stop=undefined;
    const config=readConfig({...environment,VOICE_PERSONAL_MEMORY:enabled?'1':'0',
      VOICE_PERSONAL_FOLLOWUP:enabled?environment.VOICE_PERSONAL_FOLLOWUP:'0'});
    const accounts=await prepareAccounts(config);
    const personalMemory=await preparePersonalMemory(config);
    assert.ok(accounts);assert.equal(Boolean(personalMemory),enabled);
    serverAccounts=accounts;
    const api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts,personalMemory,
      staticRoot:resolve(root,'apps/voice-web/dist'),
      callDependencies:{llm:{async chat(messages){prompts.push(messages.map(message=>({role:message.role,content:message.content})));
        return {role:'assistant',content:'Тестовый ответ.'};}}}});
    stop=api.close;
    api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
    const address=api.server.address();assert.ok(address&&typeof address==='object');config.PORT=address.port;
    base=`http://127.0.0.1:${address.port}`;
  }
  await start(true);
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  t.after(()=>browser.close());
  const suffix=randomUUID().slice(0,8),password='synthetic-live-password';
  async function connect(account:string,action:'register'|'login',enabled=true){
    const context=await browser.newContext();context.setDefaultTimeout(5000);
    const login=account+'-'+suffix;
    const auth=await context.request.post(base+'/api/auth/'+action,{headers:{Origin:base},data:{login,password}});
    assert.equal(auth.status(),200,await auth.text());
    const page=await context.newPage(),inputReceipts:number[]=[],deliveryReceipts:number[]=[];
    type TestSocket={on:(name:'framereceived',listener:(frame:{payload:string|Buffer})=>void)=>void};
    page.on('websocket',(socket:TestSocket)=>socket.on('framereceived',({payload})=>{
      if(typeof payload!=='string')return;
      const event=JSON.parse(payload);
      if(event.type==='memory_write'&&event.kind==='input'&&event.status==='complete')inputReceipts.push(event.turnId);
      if(event.type==='memory_write'&&event.kind==='delivery'&&event.status==='complete')deliveryReceipts.push(event.turnId);
    }));
    await page.goto(base);
    await page.locator('.account-bar').getByText(login,{exact:true}).waitFor();
    await page.getByRole('button',{name:'Написать'}).click();
    if(enabled)await page.getByText('Личная память подключена.',{exact:true}).waitFor();
    return {context,page,inputReceipts,deliveryReceipts};
  }
  async function send({page}:Awaited<ReturnType<typeof connect>>,text:string){
    await wait(225); // Text entry is rate-limited per socket.
    const entries=page.locator('article.user p');
    const count=await entries.count();
    await page.getByLabel('Сообщение').fill(text);await page.getByRole('button',{name:'Отправить'}).click();
    await entries.nth(count).waitFor();
    assert.equal(await entries.nth(count).textContent(),text);
  }
  async function until(predicate:()=>boolean){for(let n=0;n<200;n++){if(predicate())return;await wait(25);}throw new Error('Timed out');}
  const a=await connect('alice','register');
  await send(a,'Обращайся ко мне на вы.');
  await until(()=>a.inputReceipts.length===1);
  await a.page.getByText('Тестовый ответ.',{exact:true}).waitFor();
  await send(a,'Я готовлю проект маяк.');
  await until(()=>a.inputReceipts.length===2);
  await until(()=>a.deliveryReceipts.length===2);
  const firstVisit='Я ходил к хирургу.';
  const visitQuestion='А ты помнишь, куда я ходил?';
  const noVisit='Не могу вспомнить. А куда?';
  const formalVisit=/^(?:Помню, вы ходили к хирургу|Да, помню[.] К хирургу)[.]$/;
  const misheard='Я говорю хирурга.';
  await send(a,'Я не ходил в кино.');
  await send(a,misheard);
  await until(()=>a.inputReceipts.length===4&&a.deliveryReceipts.length===4);
  await send(a,visitQuestion);
  await a.page.getByText(noVisit,{exact:true}).waitFor();
  const transcript=a.page.getByRole('article').filter({hasText:misheard});
  await transcript.getByRole('button',{name:'Исправить в памяти'}).click();
  await transcript.getByLabel('Исправленный текст').fill(firstVisit);
  await transcript.getByRole('button',{name:'Сохранить исправление'}).click();
  await a.page.getByText('Реплика исправлена в личной памяти.',{exact:true}).waitFor();
  await a.context.close();

  const a2=await connect('alice','login'),b=await connect('bob','register');
  if(followup){
    const runtimeToken=environment.VOICE_MEMORY_RUNTIME_TOKEN;
    const memoryUrl=environment.VOICE_MEMORY_URL;
    const registry=createLocalIntegrationCredentialAuthority([{applicationId:'voice-web',service:'memory',
      baseUrl:memoryUrl,tokenSha256:hash(runtimeToken)}]);
    const endpoint={applicationId:'voice-web',baseUrl:memoryUrl,token:runtimeToken,credentialAuthority:registry};
    const cookie=(await a2.context.cookies()).find((item:{name:string})=>item.name==='voice_session');
    const admission=await serverAccounts!.resolve({headers:{cookie:'voice_session='+cookie!.value}} as IncomingMessage);
    assert.ok(admission);
    const historical='history.'+randomUUID();
    const memory=await openMemorySession(endpoint,admission,
      {...personalContactFor(admission.scope,'other'),clientSession:historical},historical);
    const historicalJournal=await MemoryJournal.open(join(directory,'historical-journal'),{followupTimeZone:'UTC'});
    try{
      const date=new Date(Date.now()-3*86_400_000);
      const dateText=new Intl.DateTimeFormat('ru-RU',{timeZone:'UTC',day:'numeric',month:'long'}).format(date);
      const entry=await historicalJournal.reserve(admission,memory,{callId:historical,turnId:'one',sourceId:'one',
        sourceRevision:1,at:new Date(Date.now()-5*86_400_000).toISOString(),modality:'voice',
        text:'У меня будет собеседование '+dateText+'.'});
      await historicalJournal.flush(endpoint,admission,memory,entry.group);
    }finally{await historicalJournal.close();}
    const proposal='Есть новости о собеседовании?',invitation='Давай поговорим о собеседовании.';
    const originalFetch=globalThis.fetch;
    let confirmed=false,linked=false;
    const probe=t.mock.method(globalThis,'fetch',async(...args:Parameters<typeof fetch>)=>{
      const response=await originalFetch(...args);
      if(String(args[0]).endsWith('/plan-followup')&&response.ok){
        const operation=JSON.parse(String(args[1]?.body)).op;
        const ack=await response.clone().json() as {status:string};
        if(operation==='confirm')confirmed=ack.status==='delivered';
        if(operation==='reply')linked=ack.status==='recorded';
      }
      return response;
    });
    const parallel=await connect('alice','login');
    try{
      await send(b,invitation);
      await b.page.getByText('Конечно. Что хочется обсудить?',{exact:true}).waitFor();
      await send(a2,'А ты помнишь про моё собеседование?');
      await until(()=>confirmed);
      await send(parallel,invitation);
      await parallel.page.getByText('Конечно. Что хочется обсудить?',{exact:true}).waitFor();
      await until(()=>parallel.inputReceipts.length===1&&parallel.deliveryReceipts.length===1);
      assert.equal((await a2.page.getByText(proposal,{exact:true}).count())+
        (await parallel.page.getByText(proposal,{exact:true}).count()),1);
      assert.equal(await b.page.getByText(proposal,{exact:true}).count(),0);
      const shortReply='Да, прошло хорошо.';
      await send(a2,shortReply);
      await until(()=>linked&&a2.inputReceipts.length===2&&a2.deliveryReceipts.length===2);
      assert.match(forText(shortReply)![0].content,/Не додумывай исход и не задавай тот же вопрос снова/);
      await send(parallel,'Помнишь, как прошло собеседование?');
      await parallel.page.getByText('Помню, собеседование прошло хорошо.',{exact:true}).waitFor();
      await send(parallel,invitation);
      await parallel.page.getByText('Помню, собеседование прошло хорошо.',{exact:true}).nth(1).waitFor();
      assert.equal(await parallel.page.getByText(proposal,{exact:true}).count(),0);
      await send(parallel,'Меня взяли после собеседования?');
      await parallel.page.getByText('Помню, собеседование прошло хорошо. А вот какое решение приняли, я не знаю.',{exact:true}).waitFor();
      await send(b,'Как прошло собеседование?');
      await b.page.getByText('Не помню, чем всё закончилось.',{exact:true}).waitFor();
      const answer=a2.page.getByRole('article').filter({hasText:shortReply});
      await answer.getByRole('button',{name:'Забыть реплику'}).click();
      await answer.getByRole('button',{name:'Подтвердить удаление'}).click();
      await a2.page.getByText('Реплика удалена из личной памяти.',{exact:true}).waitFor();
      await send(parallel,'Помнишь, как прошло интервью?');
      await parallel.page.getByText('Не помню, чем всё закончилось.',{exact:true}).waitFor();
    }finally{probe.mock.restore();await parallel.context.close();}
  }
  const natural='Помнишь, что я рассказывал в прошлом разговоре о маяке?';
  const beforeRecall=a2.inputReceipts.length;
  await send(a2,natural);
  await until(()=>!!forText(natural));
  assert.equal(JSON.parse(forText(natural)!.at(-2)!.content).предыдущая_реплика,'Я готовлю проект маяк.');
  assert.equal(a2.inputReceipts.length,beforeRecall);
  const question='Процитируй дословно, что я рассказывал в прошлом разговоре о маяке?';
  await send(a2,question);
  await a2.page.getByText(/«Я готовлю проект маяк\.»/).waitFor();
  await send(b,question);
  await b.page.getByText('Не могу вспомнить. А о чём именно шла речь?',{exact:true}).waitFor();
  assert.equal(prompts.some(messages=>messages.some(message=>message.content===question)),false);
  await send(a2,visitQuestion);
  await a2.page.getByText(formalVisit).waitFor();
  await send(b,visitQuestion);
  await b.page.getByText(noVisit,{exact:true}).waitFor();
  assert.equal(prompts.some(messages=>messages.some(message=>message.content===visitQuestion)),false);
  const latestVisit='Вчера я ходил в театр.';
  const theaterRecall=/^(?:Помню, вы ходили в театр|Да, помню[.] В театр)[.]$/;
  const beforeVisit=a2.inputReceipts.length;
  await send(a2,latestVisit);
  await until(()=>a2.inputReceipts.length>beforeVisit);
  await send(a2,visitQuestion);
  await a2.page.getByText(theaterRecall).waitFor();
  await send(a2,'Помнишь, что я рассказывал вчера про маяк?');
  await a2.page.getByText('Не могу вспомнить. А о чём именно шла речь?',{exact:true}).waitFor();
  const aliceQuestion='Сравни поезд и самолёт для первого аккаунта.';
  const bobQuestion='Сравни поезд и самолёт для второго аккаунта.';
  await send(a2,aliceQuestion);
  await send(b,bobQuestion);
  await until(()=>!!forText(aliceQuestion)&&!!forText(bobQuestion));
  assert.match(forText(aliceQuestion)![0].content,/Обращайся к собеседнику на «вы»/);
  assert.doesNotMatch(forText(aliceQuestion)![0].content,/исход и не задавай тот же вопрос снова/);
  assert.doesNotMatch(forText(bobQuestion)![0].content,/Обращайся к собеседнику на «вы»/);
  assert.doesNotMatch(JSON.stringify(forText(aliceQuestion)),/Я готовлю проект маяк/);
  await send(a2,'Мой второй проект январь.');
  const source=a2.page.getByRole('article').filter({hasText:'Мой второй проект январь.'});
  await source.getByRole('button',{name:'Исправить в памяти'}).click();
  await source.getByLabel('Исправленный текст').fill('Мой второй проект август.');
  await source.getByRole('button',{name:'Сохранить исправление'}).click();
  await a2.page.getByText('Реплика исправлена в личной памяти.',{exact:true}).waitFor();
  const a3=await connect('alice','login');
  await send(a3,visitQuestion);
  await a3.page.getByText('А когда это было?',{exact:true}).waitFor();
  await send(a3,'Вчера.');
  await a3.page.getByText(theaterRecall).waitFor();
  const laterVisit=a2.page.getByRole('article').filter({hasText:latestVisit});
  await laterVisit.getByRole('button',{name:'Забыть реплику'}).click();
  await laterVisit.getByRole('button',{name:'Подтвердить удаление'}).click();
  await a2.page.getByText('Реплика удалена из личной памяти.',{exact:true}).waitFor();
  await send(a3,visitQuestion);
  await a3.page.getByText(formalVisit).waitFor();
  const mixed='Помнишь про маяк? Его перенесли.';
  const beforeMixed=a3.inputReceipts.length;
  await send(a3,mixed);
  await until(()=>a3.inputReceipts.length>beforeMixed&&!!forText(mixed));
  assert.equal(a3.inputReceipts.length,beforeMixed+1);
  assert.match(JSON.stringify(forText(mixed)),/готовлю проект маяк/u);
  const next='А какую музыку послушать?';
  await send(a3,next);
  await until(()=>!!forText(next));
  assert.doesNotMatch(JSON.stringify(forText(next)),/готовлю проект маяк/u);
  await send(a3,'Процитируй мои слова в прошлом разговоре про август.');
  await a3.page.getByText(/«Мой второй проект август\.»/).waitFor();
  await send(a3,'Помнишь, что я рассказывал в прошлом разговоре про январь?');
  await a3.page.getByText('Не могу вспомнить. А о чём именно шла речь?',{exact:true}).waitFor();
  const corrected=a2.page.getByRole('article').filter({hasText:'Мой второй проект август.'});
  await corrected.getByRole('button',{name:'Забыть реплику'}).click();
  await corrected.getByRole('button',{name:'Подтвердить удаление'}).click();
  await a2.page.getByText('Реплика удалена из личной памяти.',{exact:true}).waitFor();
  const beforeAddressChange=a2.inputReceipts.length;
  await send(a2,'Обращайся ко мне на ты.');
  await until(()=>a2.inputReceipts.length>beforeAddressChange);
  await a3.context.close();
  const a4=await connect('alice','login');
  const updated='Помнишь про маяк?';
  await send(a4,updated);
  await until(()=>!!forText(updated));
  const reports=JSON.parse(forText(updated)!.at(-2)!.content);
  assert.equal(reports.предыдущая_реплика,mixed);
  assert.deepEqual(reports.более_ранние_слова,['Я готовлю проект маяк.']);
  await send(a4,'Помнишь, что я рассказывал в прошлом разговоре про август?');
  await a4.page.getByText('Не могу вспомнить. А о чём именно шла речь?',{exact:true}).waitFor();
  const nextQuestion='А что посмотреть вечером?';
  await send(a4,nextQuestion);
  await until(()=>!!forText(nextQuestion));
  assert.match(forText(nextQuestion)![0].content,/Обращайся к собеседнику на «ты»/);
  const early='Мы решили проверить фонарь в субботу.';
  await send(a4,early);
  for(let n=0;n<21;n++)
    await send(a4,'Проверка длинного разговора номер '+n+'.');
  await until(()=>a4.inputReceipts.length>=23);
  assert.equal(JSON.stringify(prompts.at(-1)).includes(early),false);
  await send(a4,'Что мы решили про фонарь?');
  await a4.page.locator('article.assistant').getByText(early,{exact:true}).waitFor();
  await Promise.all([a2.context.close(),b.context.close()]);
  for(const entry of ['Вчера у меня была репетиция на сцене.','Позавчера у меня была репетиция в студии.']){
    const before=a4.inputReceipts.length;
    await send(a4,entry);
    await until(()=>a4.inputReceipts.length>before);
  }
  await a4.context.close();
  const nextCall=await connect('alice','login');
  await send(nextCall,'Помнишь про мою репетицию?');
  await nextCall.page.getByText('А когда это было?',{exact:true}).waitFor();
  await send(nextCall,'Вчера.');
  await until(()=>!!forText('Вчера.'));
  assert.match(JSON.stringify(forText('Вчера.')),/на сцене/);
  assert.doesNotMatch(JSON.stringify(forText('Вчера.')),/в студии/);
  await send(nextCall,'А дословно?');
  await nextCall.page.getByText('«Вчера у меня была репетиция на сцене.»',{exact:true}).waitFor();
  assert.deepEqual(nextCall.inputReceipts,[]);
  await nextCall.context.close();

  await start(false);
  const disabled=await connect('alice','login',false);
  const unsaved='Мой проект для выключенной памяти называется буксир.';
  await send(disabled,unsaved);
  await disabled.page.getByText('Тестовый ответ.',{exact:true}).waitFor();
  await send(disabled,visitQuestion);
  await until(()=>!!forText(visitQuestion));
  assert.doesNotMatch(JSON.stringify(forText(visitQuestion)),/хирург/iu);
  assert.deepEqual(disabled.inputReceipts,[]);
  assert.doesNotMatch(forText(unsaved)![0].content,/Обращайся к собеседнику на «ты»/);
  await disabled.context.close();

  await start(true);
  const restored=await connect('alice','login');
  await send(restored,question);
  await restored.page.getByText('«Я готовлю проект маяк.» «Помнишь про маяк? Его перенесли.»',{exact:true}).waitFor();
  await send(restored,'Что я рассказывал в прошлом разговоре про буксир?');
  await restored.page.getByText('Не могу вспомнить. А о чём именно шла речь?',{exact:true}).waitFor();
  await send(restored,visitQuestion);
  await restored.page.getByText(/^(?:Помню, ты ходил к хирургу|Да, помню[.] К хирургу)[.]$/).waitFor();
});
