import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import test from 'node:test';
import { WebSocket, WebSocketServer } from 'ws';
import type { ServerEvent } from '@voice/voice-protocol';
import { createVoiceServer } from '../src/index.ts';
import { readConfig } from '../src/config.ts';
import { admitProduct, createLocalProductAuthority, type ProductScope } from '../src/product-access.ts';
import type { IncomingMessage } from 'node:http';

const demo = decodeURIComponent(new URL('../../../projects/voice-demo/project.json', import.meta.url).pathname);
const config = () => readConfig({VOICE_PROJECT_CONFIG:demo,VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',
  XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key',WAITING_PHRASES_MODE:'off',MAX_CONCURRENT_CALLS:'8'});

type Entry = {key:string;ref:string;scope:ProductScope;controller:AbortController};
function entry(key:string,ref:string,applicationId:string,tenantId:string,personaId:string,guest=false):Entry {
  return {key,ref,controller:new AbortController(),scope:{applicationId,tenantId,recipientId:guest?'guest':'same-recipient',
    subjectId:guest?null:'same-user',contactId:'same-contact',channelId:'same-channel',audience:guest?['guest']:['same-recipient'],
    personaIds:[personaId],actions:['call','diagnostics'],revision:'one',expiresAt:Date.now()+60_000}};
}

/** Local integration fixture only: bearer cookies replace a real product login. */
async function fixture(t:test.TestContext,options:{legacyCatalog?:boolean}={}) {
  const entries = {
    alice:entry('a'.repeat(48),'A'.repeat(48),'app-a','tenant-a','liora'),
    bob:entry('a'.repeat(48),'B'.repeat(48),'app-a','tenant-b','tatiana'),
    carol:entry('b'.repeat(48),'C'.repeat(48),'app-b','tenant-a','liora'),
    guest:entry('a'.repeat(48),'D'.repeat(48),'app-a','tenant-a','liora',true),
  };
  let available=true;
  const authority=createLocalProductAuthority([{applicationId:'app-a',key:entries.alice.key},{applicationId:'app-b',key:entries.carol.key}],async(applicationId,reference)=>{
    if(!available)return null;
    const item=Object.values(entries).find(e=>e.scope.applicationId===applicationId&&reference===e.ref);
    return item?{scope:item.scope,signal:item.controller.signal,current:()=>available&&!item.controller.signal.aborted}:null;
  });
  let blockedSignal:AbortSignal|undefined;
  let modelStarted:()=>void=()=>{};
  const modelWaiting=new Promise<void>(resolve=>{modelStarted=resolve;});
  let speechSignal:AbortSignal|undefined;
  let speechStarted:()=>void=()=>{};
  const speechWaiting=new Promise<void>(resolve=>{speechStarted=resolve;});
  const staticRoot=decodeURIComponent(new URL('../../../apps/voice-web/dist',import.meta.url).pathname);
  const api=createVoiceServer(config(),{engine:'pipecat',ready:true,model:'fake',error:null},{productAuthority:authority,staticRoot,callDependencies:{
    voice:async()=>({sendAudio(){},mute(){},close(){}}),
    llm:{async chat(messages,_tools,signal){
      if(messages.at(-1)?.content.includes('задержка')){
        blockedSignal=signal;modelStarted();
        await new Promise<void>(resolve=>{if(signal.aborted)resolve();else signal.addEventListener('abort',()=>resolve(),{once:true});});
      }
      return {role:'assistant',content:messages.at(-1)?.content.includes('длинный')?'Звук продолжается.':'Ответ готов.'};
    }},
    speech:async options=>{
      let text='';
      return {append(value:string){text+=value;},async finish(){
        const pcm=text.includes('Звук продолжается')?Buffer.alloc(96_000).toString('base64'):'AQA=';
        await options.onAudio({pcm,sampleRate:24000,segmentId:0,text});
        if(text.includes('Звук продолжается')){
          speechSignal=options.signal;speechStarted();
          await new Promise<void>(resolve=>{if(options.signal.aborted)resolve();else options.signal.addEventListener('abort',()=>resolve(),{once:true});});
          await options.onAudio({pcm:'AgA=',sampleRate:24000,segmentId:0,text});
        }
        options.onSegmentEnd(0,text);
      },done:Promise.resolve(),close(){}};
    },
  }});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const addr=api.server.address();assert.ok(addr&&typeof addr==='object');
  const backend=`127.0.0.1:${addr.port}`;

  function user(cookie:string|undefined) {
    const match=/^test-session=(alice|bob|carol|guest)$/.exec(cookie??'');
    return match?entries[match[1] as keyof typeof entries]:undefined;
  }
  const proxy=createServer(async(req,res)=>{
    const current=user(req.headers.cookie);
    if(!current||current.controller.signal.aborted){res.writeHead(401);res.end();return;}
    try{
      // Reconstruct headers from the authenticated product session; ignore all browser-provided service headers.
      const upstream=await fetch(`http://${backend}${req.url}`,{headers:{'x-voice-product-key':current.key,'x-voice-access-ref':current.ref}});
      res.writeHead(upstream.status,{'Content-Type':upstream.headers.get('content-type')??'application/octet-stream'});
      let body=Buffer.from(await upstream.arrayBuffer());
      if(req.url==='/'&&upstream.ok)body=Buffer.from(body.toString('utf8').replace('</head>','<meta name="voice-protected-required" content="1"></head>'));
      if(req.url==='/api/personas'&&upstream.ok&&options.legacyCatalog){const catalog=JSON.parse(body.toString('utf8'));delete catalog.protectedModeV1;body=Buffer.from(JSON.stringify(catalog));}
      res.end(body);
    }catch{res.writeHead(502);res.end();}
  });
  const wss=new WebSocketServer({noServer:true});
  const upstreamSockets=new Set<WebSocket>();
  proxy.on('upgrade',(req,socket,head)=>{
    const current=user(req.headers.cookie);
    if(!current||current.controller.signal.aborted){socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n');socket.destroy();return;}
    const upstream=new WebSocket(`ws://${backend}/ws`,{origin:'http://127.0.0.1:4317',headers:{'x-voice-product-key':current.key,'x-voice-access-ref':current.ref}});
    upstreamSockets.add(upstream);upstream.on('close',()=>upstreamSockets.delete(upstream));
    upstream.on('error',()=>socket.destroy());
    upstream.on('open',()=>wss.handleUpgrade(req,socket,head,downstream=>{
      downstream.on('error',()=>upstream.terminate());
      downstream.on('message',(data,binary)=>{if(upstream.readyState===WebSocket.OPEN)upstream.send(data,{binary});});
      upstream.on('message',(data,binary)=>{if(downstream.readyState===WebSocket.OPEN)downstream.send(data,{binary});});
      downstream.on('close',()=>upstream.close());
      upstream.on('close',()=>downstream.close());
    }));
  });
  proxy.listen(0,'127.0.0.1');await once(proxy,'listening');
  const proxyAddr=proxy.address();assert.ok(proxyAddr&&typeof proxyAddr==='object');
  const host=`127.0.0.1:${proxyAddr.port}`;
  t.after(async()=>{
    for(const ws of wss.clients)ws.terminate();
    for(const ws of upstreamSockets)ws.terminate();
    await new Promise<void>(resolve=>wss.close(()=>resolve()));
    await new Promise<void>(resolve=>proxy.close(()=>resolve()));
    await api.close();
  });
  const request=(who:keyof typeof entries,path:string,headers:Record<string,string>={})=>fetch(`http://${host}${path}`,{headers:{cookie:`test-session=${who}`,...headers}});
  async function connect(who:keyof typeof entries,mode:'text'|'voice',personaId?:string,modern=true,extra:Record<string,unknown>={}){
    const ws=new WebSocket(`ws://${host}/ws`,{headers:{cookie:`test-session=${who}`}});
    const events:ServerEvent[]=[];
    ws.on('error',()=>{});
    ws.on('message',raw=>events.push(JSON.parse(raw.toString()) as ServerEvent));
    await once(ws,'open');
    ws.send(JSON.stringify({type:'start',mode,sampleRate:24000,...(personaId?{personaId}:{}),...(modern?{protectedModeV1:1}:{}),...extra}));
    return {ws,events};
  }
  async function until(fn:()=>boolean){
    const end=Date.now()+3000;
    while(!fn()){if(Date.now()>end)throw new Error('Timed out waiting for an event');await new Promise(r=>setTimeout(r,5));}
  }
  return {entries,backend,host,request,connect,until,modelWaiting,speechWaiting,blockedSignal:()=>blockedSignal,speechSignal:()=>speechSignal,disconnectAuthority(){available=false;for(const e of Object.values(entries))e.controller.abort();}};
}

test('protected product proxy binds calls, catalog and diagnostics to the authenticated recipient', {timeout:10000}, async t=>{
  const f=await fixture(t);
  assert.equal((await fetch(`http://${f.backend}/api/personas`)).status,403);
  assert.equal((await fetch(`http://${f.backend}/api/personas`,{headers:{'x-voice-product-key':'z'.repeat(48),'x-voice-access-ref':f.entries.alice.ref}})).status,403);
  assert.equal((await fetch(`http://${f.backend}/api/personas`,{headers:{'x-voice-product-key':f.entries.carol.key,'x-voice-access-ref':f.entries.alice.ref}})).status,403);
  const catalog=await (await f.request('alice','/api/personas',{'x-voice-product-key':f.entries.bob.key,'x-voice-access-ref':f.entries.bob.ref})).json() as any;
  assert.equal(catalog.protectedModeV1,1);
  assert.equal(catalog.defaultPersonaId,'liora');
  assert.deepEqual(catalog.personas.map((p:any)=>p.id),['liora']);
  const alice=await f.connect('alice','text');
  await f.until(()=>alice.events.some(e=>e.type==='state'&&e.state==='listening'));
  const info=alice.events.find(e=>e.type==='call_info');assert.ok(info?.type==='call_info');
  alice.ws.send(JSON.stringify({type:'text',text:'Частный текст для теста'}));
  await f.until(()=>alice.events.some(e=>e.type==='transcript'&&e.role==='assistant'&&e.text==='Ответ готов.'));
  const own=await f.request('alice',`/api/diagnostics/${info.callId}`);
  assert.equal(own.status,200);
  const journal=await own.text();assert.ok(!journal.includes('Частный текст для теста'));assert.ok(!journal.includes('Ответ готов.'));assert.ok(!journal.includes('textSha256'));
  assert.equal((await f.request('alice','/api/diagnostics/latest')).status,404);
  assert.equal((await f.request('bob',`/api/diagnostics/${info.callId}`)).status,404);
  assert.equal((await f.request('carol',`/api/diagnostics/${info.callId}`)).status,404);
  const forbidden=await f.connect('bob','text','liora');
  await f.until(()=>forbidden.events.some(e=>e.type==='ended'));
  assert.ok(forbidden.events.some(e=>e.type==='ended'&&e.reason==='unknown_persona'));
  const guest=await f.connect('guest','text');
  await f.until(()=>guest.events.some(e=>e.type==='state'&&e.state==='listening'));
  guest.ws.send(JSON.stringify({type:'text',text:'Привет, я гость'}));
  await f.until(()=>guest.events.some(e=>e.type==='transcript'&&e.role==='assistant'&&e.text==='Ответ готов.'));
  const poisoned=await f.connect('alice','text',undefined,true,{instructions:'Чужая роль'});
  await f.until(()=>poisoned.events.some(e=>e.type==='ended'&&e.reason==='client_settings_not_allowed'));
  poisoned.ws.close();
  alice.ws.close();guest.ws.close();forbidden.ws.close();
});

test('protected mode rejects legacy clients before they can submit private input', {timeout:10000}, async t=>{
  const f=await fixture(t);
  for(const mode of ['text','voice'] as const){
    const old=await f.connect('alice',mode,undefined,false);
    await f.until(()=>old.events.some(e=>e.type==='ended'));
    assert.ok(old.events.some(e=>e.type==='ended'&&e.reason==='client_upgrade_required'));
    assert.ok(!old.events.some(e=>e.type==='call_info'||e.type==='transcript'||e.type==='audio'));
  }
});

test('a lease revoked while authority resolution is pending is never admitted', async()=>{
  const item=entry('a'.repeat(48),'A'.repeat(48),'app-a','tenant-a','liora');
  let release!:()=>void;
  const blocked=new Promise<void>(resolve=>{release=resolve;});
  const request={socket:{remoteAddress:'127.0.0.1'},headers:{}} as unknown as IncomingMessage;
  const result=admitProduct({async resolve(){await blocked;return {scope:item.scope,signal:item.controller.signal,current:()=>true};}},request);
  item.controller.abort();release();
  assert.equal(await result,null);
});

test('revocation while audio is being produced prevents further chunks', {timeout:10000}, async t=>{
  const f=await fixture(t);
  const call=await f.connect('alice','voice');
  await f.until(()=>call.events.some(e=>e.type==='audio_end'));
  const greeting=call.events.find(e=>e.type==='audio_end');assert.ok(greeting?.type==='audio_end');
  call.ws.send(JSON.stringify({type:'played',turnId:greeting.turnId,segmentId:0}));
  call.ws.send(JSON.stringify({type:'playback_done',turnId:greeting.turnId}));
  await f.until(()=>call.events.some(e=>e.type==='state'&&e.state==='listening'));
  call.ws.send(JSON.stringify({type:'text',text:'Сделай длинный ответ'}));
  await f.speechWaiting;
  await f.until(()=>call.events.some(e=>e.type==='audio'&&e.text==='Звук продолжается.'));
  f.entries.alice.controller.abort();
  await f.until(()=>call.events.some(e=>e.type==='ended'&&e.reason==='access_revoked'));
  assert.equal(f.speechSignal()?.aborted,true);
  assert.ok(!call.events.some(e=>e.type==='audio'&&e.pcm==='AgA='));
});

test('an expired or unverifiable product lease is rejected', {timeout:10000}, async t=>{
  const f=await fixture(t);
  let clock=Date.now();
  const now=t.mock.method(Date,'now',()=>clock);
  const until=async(predicate:()=>boolean)=>{
    const deadline=performance.now()+3000;
    while(!predicate()){
      assert.ok(performance.now()<deadline,'Timed out waiting for lease expiry');
      await new Promise<void>(resolve=>setTimeout(resolve,5));
    }
  };
  try {
    // Keep admission valid until the connection is listening. The real expiry
    // timer still runs and rechecks Date.now when it fires.
    f.entries.alice.scope.expiresAt=clock+80;
    const call=await f.connect('alice','text');
    await until(()=>call.events.some(e=>e.type==='state'&&e.state==='listening'));
    assert.ok(!call.events.some(e=>e.type==='ended'));
    const advancedAt=performance.now();
    clock=f.entries.alice.scope.expiresAt;
    await until(()=>call.events.some(e=>e.type==='ended'&&e.reason==='access_revoked'));
    assert.ok(performance.now()-advancedAt<3000);
    assert.equal((await f.request('alice','/api/personas')).status,403);
  } finally {
    now.mock.restore();
  }
});

test('revocation cancels the active turn and removes its journal', {timeout:10000}, async t=>{
  const f=await fixture(t);
  const call=await f.connect('alice','voice');
  await f.until(()=>call.events.some(e=>e.type==='audio_end'));
  const info=call.events.find(e=>e.type==='call_info');assert.ok(info?.type==='call_info');
  const greeting=call.events.find(e=>e.type==='audio_end');assert.ok(greeting?.type==='audio_end');
  call.ws.send(JSON.stringify({type:'played',turnId:greeting.turnId,segmentId:0}));
  call.ws.send(JSON.stringify({type:'playback_done',turnId:greeting.turnId}));
  await f.until(()=>call.events.some(e=>e.type==='state'&&e.state==='listening'));
  call.ws.send(JSON.stringify({type:'text',text:'Проверь задержка'}));
  await f.modelWaiting;
  f.entries.alice.controller.abort();
  await f.until(()=>call.events.some(e=>e.type==='ended'&&e.reason==='access_revoked'));
  assert.equal(f.blockedSignal()?.aborted,true);
  assert.ok(!call.events.some(e=>e.type==='transcript'&&e.role==='assistant'&&e.text==='Ответ готов.'));
  assert.equal((await f.request('bob',`/api/diagnostics/${info.callId}`)).status,404);
});

test('loss of the authority ends an active connection instead of keeping a stale grant', {timeout:10000}, async t=>{
  const f=await fixture(t);
  const call=await f.connect('alice','text');
  await f.until(()=>call.events.some(e=>e.type==='state'&&e.state==='listening'));
  f.disconnectAuthority();
  await f.until(()=>call.events.some(e=>e.type==='ended'&&e.reason==='access_revoked'));
});

test('browser clears the protected conversation when access is revoked', {timeout:20000,skip:!process.env.PLAYWRIGHT_PATH}, async t=>{
  const f=await fixture(t);
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio','--autoplay-policy=no-user-gesture-required']});
  t.after(()=>browser.close());
  const context=await browser.newContext();
  await context.addCookies([{name:'test-session',value:'alice',url:`http://${f.host}`}]);
  const page=await context.newPage();
  await page.goto(`http://${f.host}/`);
  await page.getByRole('button',{name:'Написать'}).click();
  const input=page.getByRole('textbox',{name:'Сообщение'});
  await input.fill('Частный текст для теста');
  await page.getByRole('button',{name:'Отправить'}).click();
  await page.getByText('Ответ готов.',{exact:true}).waitFor();
  f.entries.alice.controller.abort();
  await page.getByText('Доступ к разговору отозван.').waitFor();
  assert.equal(await page.getByText('Частный текст для теста').count(),0);
  assert.equal(await page.getByText('Ответ готов.',{exact:true}).count(),0);
});

test('browser requiring protection refuses a server without the capability', {timeout:20000,skip:!process.env.PLAYWRIGHT_PATH}, async t=>{
  const f=await fixture(t,{legacyCatalog:true});
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio']});
  t.after(()=>browser.close());
  const context=await browser.newContext();
  await context.addCookies([{name:'test-session',value:'alice',url:`http://${f.host}`}]);
  const page=await context.newPage();
  let sockets=0;page.on('websocket',()=>{sockets++;});
  await page.goto(`http://${f.host}/`);
  await page.getByRole('button',{name:'Написать'}).click();
  await page.getByText('Защищённое подключение недоступно.').waitFor();
  assert.equal(sockets,0);
  assert.equal(await page.getByRole('textbox',{name:'Сообщение'}).count(),0);
});

test('browser stops queued protected audio when access is revoked', {timeout:20000,skip:!process.env.PLAYWRIGHT_PATH}, async t=>{
  const f=await fixture(t);
  const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH!);
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--mute-audio','--autoplay-policy=no-user-gesture-required']});
  t.after(()=>browser.close());
  const context=await browser.newContext();
  await context.addCookies([{name:'test-session',value:'alice',url:`http://${f.host}`}]);
  const page=await context.newPage();
  await page.addInitScript(()=>{
    const state=window as typeof window&{testAudioStops:number};state.testAudioStops=0;
    const stop=AudioBufferSourceNode.prototype.stop;
    AudioBufferSourceNode.prototype.stop=function(...args){state.testAudioStops++;return stop.apply(this,args);};
    navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;
  });
  await page.goto(`http://${f.host}/`);
  await page.getByRole('button',{name:'Начать разговор'}).click();
  await page.getByRole('button',{name:'Ввод текста'}).click();
  const input=page.getByRole('textbox',{name:'Сообщение'});
  await input.fill('Сделай длинный ответ');
  await page.getByRole('button',{name:'Отправить'}).click();
  await f.speechWaiting;
  await page.getByText('Звук продолжается.',{exact:true}).waitFor();
  f.entries.alice.controller.abort();
  await page.getByText('Доступ к разговору отозван.').waitFor();
  assert.equal(await page.getByText('Звук продолжается.',{exact:true}).count(),0);
  assert.ok(await page.evaluate(()=>(window as typeof window&{testAudioStops:number}).testAudioStops)>0);
});
