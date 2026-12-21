import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { setTimeout as wait } from 'node:timers/promises';
import { bindCallMemory,type MemoryBinding,type WriteOutcome } from '../src/call-memory.ts';
import type { ProductAdmission } from '../src/product-access.ts';
import { createLocalIntegrationCredentialAuthority } from '../src/integration-credentials.ts';
import type { MemoryJournal } from '../src/memory-journal.ts';
import { createPersonalMemoryPolicy } from '../src/personal-memory-policy.ts';

test('contact preparation is outside speech, and failure or revocation blocks memory opening',async()=>{
  const controller=new AbortController();let current=true;
  const admission:ProductAdmission={signal:controller.signal,current:()=>current,scope:{
    applicationId:'voice-web',tenantId:'default',recipientId:'device',subjectId:'alice',contactId:'contact',channelId:'web',
    audience:['device'],personaIds:['liora'],actions:['call'],revision:'one',expiresAt:Date.now()+60_000}};
  let release!:()=>void,opened=false;
  const preparation=new Promise<void>(resolve=>{release=resolve;});
  const outcomes:WriteOutcome[]=[];
  const binding:MemoryBinding={
    // The shutdown tracker can observe the job, but neither service nor storage is used.
    endpoint:{get baseUrl(){opened=true;return 'invalid';}} as MemoryBinding['endpoint'],
    journal:{trackWrite:<T>(work:Promise<T>)=>work} as MemoryBinding['journal'],
    contact:{characterId:'anna',relationId:'pair',clientSession:'call',
      channelId:'web',audience:'private',sceneId:null,branchId:'main'},write:true,
    prepare:()=>preparation,verifiedAuthor:()=>admission.scope.subjectId,report:outcome=>outcomes.push(outcome),
  };
  const memory=bindCallMemory(()=>binding,admission,'anna','call')!;
  memory.input({turnId:1,modality:'voice'},'Подтверждённая реплика');
  memory.input({turnId:2,modality:'voice',speaker:'guest'},'Гость');
  assert.equal(outcomes[0]?.status,'skipped');assert.equal(opened,false);
  current=false;controller.abort();release();
  for(let n=0;n<100&&outcomes.length<2;n++)await wait(5);
  assert.equal(outcomes[1]?.status,'failed');assert.equal(opened,false);
});

test('the personal adapter retries a temporary preparation failure with the same intent',async()=>{
  const memory='http://127.0.0.1:4821/v1',profile='http://127.0.0.1:4822/v1';
  const hash=(token:string)=>createHash('sha256').update(token).digest('hex');
  const registry=createLocalIntegrationCredentialAuthority([
    {applicationId:'voice-web',service:'memory',baseUrl:memory,tokenSha256:hash('memory-token')},
    {applicationId:'voice-web',service:'user-profile',baseUrl:profile,tokenSha256:hash('profile-token')},
  ]);
  const endpoint=(baseUrl:string,token:string)=>({applicationId:'voice-web',baseUrl,token,credentialAuthority:registry});
  const memoryEndpoint=endpoint(memory,'memory-token');
  const controller=new AbortController();
  const admission:ProductAdmission={signal:controller.signal,current:()=>!controller.signal.aborted,scope:{
    applicationId:'voice-web',tenantId:'default',recipientId:'device',subjectId:'alice',contactId:'alice',channelId:'web',
    audience:['device'],personaIds:['liora'],actions:['call'],revision:'one',expiresAt:Date.now()+60_000}};
  const policy=createPersonalMemoryPolicy({endpoints:{memory:memoryEndpoint,profile:endpoint(profile,'profile-token')},
    memory:memoryEndpoint,journal:{} as MemoryJournal,characters:['anna'],outputAgent:'app',
    verifiedAuthor:()=>admission.scope.subjectId,report:()=>{}});
  const binding=policy(admission.scope,'anna','call');assert.ok(binding?.prepare);
  const original=globalThis.fetch,calls:{url:string;key:string}[]=[];
  globalThis.fetch=async(input,init)=>{
    const url=String(input),body=JSON.parse(String(init?.body)) as Record<string,string>;
    calls.push({url,key:new Headers(init?.headers).get('Idempotency-Key')!});
    if(url.endsWith('/personal-projections')&&calls.filter(call=>call.url===url).length===1)
      return new Response(null,{status:503});
    const receipt={user:body.user,persona:body.persona,relation:body.relation,channel:'web',audience:'private'};
    return Response.json(url.endsWith('/personal-projections')?{tenant:body.tenant,...receipt}:receipt);
  };
  try{await binding.prepare(admission);}finally{globalThis.fetch=original;}
  assert.equal(calls.length,4);
  assert.equal(calls[0].key,calls[2].key);assert.equal(calls[1].key,calls[3].key);
});
