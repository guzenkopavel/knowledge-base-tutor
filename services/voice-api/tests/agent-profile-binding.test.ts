import assert from 'node:assert/strict';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { WebSocket } from 'ws';
import type { ServerEvent } from '@voice/voice-protocol';
import { createVoiceServer } from '../src/index.ts';
import { readConfig } from '../src/config.ts';
import { loadProject } from '../src/project.ts';
import { bindAgentProfile } from '../src/agent-profile-binding.ts';
import { phraseMatchesRole, recordedPhrases } from '../src/reaction-pack.ts';
import type { ProductAdmission, ProductScope } from '../src/product-access.ts';
import { fixtureEndpoint } from './integration-test-credentials.ts';

const fixturePath=process.env.VOICE_PROFILE_LIVE_FIXTURE;
test('protected calls pin the same real character to two voices and abort when its authority is revoked',
  {skip:!fixturePath,timeout:15_000},async t=>{
  const {ports}=JSON.parse(await readFile(fixturePath!,'utf8')) as {ports:Record<string,number>};
  const projectFile=decodeURIComponent(new URL('../../../projects/voice-integration-pilot/project.json',import.meta.url).pathname);
  const config=readConfig({VOICE_PROJECT_CONFIG:projectFile,VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',
    XAI_API_KEY:'test-key',MISTRAL_API_KEY:'test-key',WAITING_PHRASES_MODE:'off'});
  const scope:ProductScope={applicationId:'voice-pilot',tenantId:'pilot',recipientId:'device',subjectId:'alice',
    contactId:'contact',channelId:'web',audience:['device'],personaIds:['liora','tatiana'],actions:['call','diagnostics'],
    revision:'one',expiresAt:Date.now()+60_000};
  const product=new AbortController();let card=new AbortController();let badRevision=false,missingRole=false;
  const admission:ProductAdmission={scope,signal:product.signal,current:()=>!product.signal.aborted};
  const endpoint=fixtureEndpoint(`http://127.0.0.1:${ports['agent-profile']}/v1`,['agent-profile']);
  const roleBinding={endpoint,baseRevision:1,audience:'private' as const,
    variantId:'mine',variantRevision:1,rolesByProfession:new Map([['companion',{
      role:'Спокойный собеседник для тестового продукта',reactionContexts:['teacher'] as const}]]),
    lease:{signal:card.signal,current:()=>!card.signal.aborted}};
  const profileConfig=loadProject(config).configs.get('liora')!;
  const bound=await bindAgentProfile(profileConfig,admission,'anna',roleBinding);
  assert.deepEqual(bound.config.VOICE_BEHAVIOR?.policy.reactionContexts,['teacher']);
  assert.match(bound.config.VOICE_BEHAVIOR!.sharedText,/Спокойный собеседник для тестового продукта/);
  const phrase={id:'test',text:'Ага',when:'Подтверждение',family:'acknowledge' as const};
  assert.equal(phraseMatchesRole({...phrase,context:'teacher'},bound.config.VOICE_BEHAVIOR!.policy),true);
  assert.equal(phraseMatchesRole({...phrase,context:'friend'},bound.config.VOICE_BEHAVIOR!.policy),false);
  const ready=recordedPhrases(bound.config,loadProject(config).packs.get('liora')!);
  assert.ok(ready.length>0);
  assert.ok(ready.every(p=>phraseMatchesRole(p,bound.config.VOICE_BEHAVIOR!.policy)));
  assert.ok(ready.every(p=>p.recording?.voice==='liora'));
  await assert.rejects(bindAgentProfile({...profileConfig,VOICE_EXPRESSION_MODE:'legacy'},admission,'anna',roleBinding));
  let blockedSignal:AbortSignal|undefined,started:()=>void=()=>{};
  const waiting=new Promise<void>(resolve=>{started=resolve;});
  const prompts:string[]=[];
  const server=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fake',error:null},{
    productAuthority:{async resolve(){return {scope,signal:product.signal,current:()=>!product.signal.aborted};}},
    agentProfile:(_scope,_voice,character)=>{
      assert.equal(character,'anna');
      return {endpoint,baseRevision:1,audience:'private',
        variantId:'mine',variantRevision:badRevision?999:1,
        rolesByProfession:new Map(missingRole?[]:[['companion',{
          role:'Спокойный собеседник для тестового продукта',reactionContexts:['teacher'] as const}]]),
        lease:{signal:card.signal,current:()=>!card.signal.aborted}};
    },
    callDependencies:{llm:{async chat(messages,_tools,signal){
      prompts.push(messages[0]?.content??'');
      if(messages.at(-1)?.content.includes('ожидание')){
        blockedSignal=signal;started();
        await new Promise<void>(resolve=>signal.addEventListener('abort',()=>resolve(),{once:true}));
      }
      return {role:'assistant',content:'Ответ готов.'};
    }}},
  });
  server.server.listen(0,'127.0.0.1');await once(server.server,'listening');
  t.after(()=>server.close());
  const address=server.server.address();assert.ok(address&&typeof address==='object');
  const port=address.port;
  const sockets:WebSocket[]=[];
  t.after(()=>sockets.forEach(s=>s.terminate()));
  async function connect(personaId:string){
    const ws=new WebSocket(`ws://127.0.0.1:${port}/ws`,{origin:'http://127.0.0.1:4317'});
    sockets.push(ws);const events:ServerEvent[]=[];
    ws.on('message',raw=>events.push(JSON.parse(raw.toString()) as ServerEvent));
    await once(ws,'open');ws.send(JSON.stringify({type:'start',mode:'text',sampleRate:24000,personaId,protectedModeV1:1}));
    return {ws,events};
  }
  async function until(predicate:()=>boolean){for(let i=0;i<200;i++){if(predicate())return;await new Promise(r=>setTimeout(r,10));}assert.fail('event timed out');}
  for(const persona of ['liora','tatiana']){
    const call=await connect(persona);
    await until(()=>call.events.some(e=>e.type==='state'&&e.state==='listening'));
    call.ws.send(JSON.stringify({type:'text',text:'Привет'}));
    await until(()=>call.events.some(e=>e.type==='transcript'&&e.role==='assistant'&&e.text==='Ответ готов.'));
    call.ws.close();
  }
  assert.equal(prompts.length,2);
  for(const prompt of prompts){
    assert.match(prompt,/"address":"formal"/);
    assert.match(prompt,/Спокойный собеседник для тестового продукта/);
  }
  missingRole=true;
  const noRole=await connect('liora');
  await until(()=>noRole.events.some(e=>e.type==='ended'&&e.reason==='character_unavailable'));
  assert.equal(prompts.length,2,'a role outside the product mapping cannot reach the language model');
  noRole.ws.close();missingRole=false;
  badRevision=true;
  const rejected=await connect('liora');
  await until(()=>rejected.events.some(e=>e.type==='ended'&&e.reason==='character_unavailable'));
  assert.equal(prompts.length,2,'a denied profile cannot reach the language model');
  rejected.ws.close();badRevision=false;card=new AbortController();
  const current=await connect('liora');
  await until(()=>current.events.some(e=>e.type==='state'&&e.state==='listening'));
  current.ws.send(JSON.stringify({type:'text',text:'ожидание'}));
  await waiting;card.abort();
  await until(()=>current.events.some(e=>e.type==='ended'&&e.reason==='access_revoked'));
  assert.equal(blockedSignal?.aborted,true);
  assert.ok(!current.events.some(e=>e.type==='transcript'&&e.role==='assistant'&&e.text==='Ответ готов.'));
});
