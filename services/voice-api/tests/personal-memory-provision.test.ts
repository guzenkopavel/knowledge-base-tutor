import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { createLocalIntegrationCredentialAuthority } from '../src/integration-credentials.ts';
import { PersonalProvisionUnavailable, provisionPersonalContact, retryPersonalContact } from '../src/personal-memory-provision.ts';
import type { ProductAdmission } from '../src/product-access.ts';

const memory='http://127.0.0.1:4821/v1',profile='http://127.0.0.1:4822/v1';
const digest=(token:string)=>createHash('sha256').update(token).digest('hex');
const authority=createLocalIntegrationCredentialAuthority([
  {applicationId:'voice-web',service:'memory',baseUrl:memory,tokenSha256:digest('memory-provision-token')},
  {applicationId:'voice-web',service:'user-profile',baseUrl:profile,tokenSha256:digest('profile-provision-token')},
]);
const endpoints={memory:{applicationId:'voice-web',baseUrl:memory,token:'memory-provision-token',credentialAuthority:authority},
  profile:{applicationId:'voice-web',baseUrl:profile,token:'profile-provision-token',credentialAuthority:authority}};
function lease(user='alice',recipient='device-a'):{admission:ProductAdmission;controller:AbortController}{
  const controller=new AbortController();
  return {controller,admission:{signal:controller.signal,current:()=>!controller.signal.aborted,scope:{
    applicationId:'voice-web',tenantId:'default',recipientId:recipient,subjectId:user,contactId:user,channelId:'web',
    audience:[recipient],personaIds:['liora'],actions:['call'],revision:'one',expiresAt:Date.now()+60_000}}};
}

test('preparation retries both owners with the same stable IDs and never mixes accounts or characters',async()=>{
  const calls:{url:string;key:string;body:Record<string,string>}[]=[];let failProfile=true;
  const request:typeof fetch=async(input,init)=>{
    const url=String(input),body=JSON.parse(String(init?.body)) as Record<string,string>;
    const headers=new Headers(init?.headers);calls.push({url,key:headers.get('Idempotency-Key')!,body});
    if(url.endsWith('/personal-projections')&&failProfile){failProfile=false;return new Response(null,{status:503});}
    const common={user:body.user,persona:body.persona,relation:body.relation,channel:'web',audience:'private'};
    return Response.json(url.endsWith('/personal-projections')?{tenant:body.tenant,...common}:common);
  };
  const {admission}=lease();
  await assert.rejects(provisionPersonalContact(endpoints,admission,'anna',undefined,request),
    (error:unknown)=>error instanceof PersonalProvisionUnavailable&&error.code==='unavailable');
  const first=await provisionPersonalContact(endpoints,admission,'anna',undefined,request);
  assert.equal(first.characterId,'anna');
  assert.equal(calls[0]!.key,calls[2]!.key);assert.equal(calls[1]!.key,calls[3]!.key);
  assert.deepEqual(calls[0]!.body,calls[2]!.body);assert.deepEqual(calls[1]!.body,calls[3]!.body);
  const anotherDevice=await provisionPersonalContact(endpoints,lease('alice','device-b').admission,'anna',undefined,request);
  const anotherPerson=await provisionPersonalContact(endpoints,lease('bob').admission,'anna',undefined,request);
  const anotherCharacter=await provisionPersonalContact(endpoints,admission,'other',undefined,request);
  assert.equal(first.relationId,anotherDevice.relationId);
  assert.notEqual(first.relationId,anotherPerson.relationId);
  assert.notEqual(first.relationId,anotherCharacter.relationId);
});

test('preparation rejects ambiguous audience, changed credentials, false receipts and revoked access',async()=>{
  const {admission,controller}=lease();let sent=0;
  const success:typeof fetch=async(input,init)=>{
    sent++;const body=JSON.parse(String(init?.body)) as Record<string,string>;
    const value={user:body.user,persona:body.persona,relation:body.relation,channel:'web',audience:'private'};
    return Response.json(String(input).endsWith('/personal-projections')?{tenant:body.tenant,...value}:value);
  };
  const ambiguous={...admission,scope:{...admission.scope,audience:['stranger']}};
  await assert.rejects(provisionPersonalContact(endpoints,ambiguous,'anna',undefined,success));assert.equal(sent,0);
  await assert.rejects(provisionPersonalContact({...endpoints,memory:{...endpoints.memory,token:'wrong'}},admission,'anna',undefined,success),
    (error:unknown)=>error instanceof PersonalProvisionUnavailable&&error.code==='denied');
  const falseReceipt:typeof fetch=async(input,init)=>{
    const response=await success(input,init);
    const value=await response.json() as Record<string,unknown>;
    return Response.json({...value,user:'someone-else'});
  };
  await assert.rejects(provisionPersonalContact(endpoints,admission,'anna',undefined,falseReceipt));
  const revoked:typeof fetch=async(input,init)=>{const response=await success(input,init);controller.abort();return response;};
  await assert.rejects(provisionPersonalContact(endpoints,admission,'anna',undefined,revoked));
});

test('background retries stop immediately on denied access, conflict or revocation',async()=>{
  for(const status of [403,409]){
    let calls=0;
    const request:typeof fetch=async()=>{calls++;return new Response(null,{status});};
    await assert.rejects(retryPersonalContact(endpoints,lease().admission,'anna',undefined,request),
      (error:unknown)=>error instanceof PersonalProvisionUnavailable&&error.code===(status===403?'denied':'conflict'));
    assert.equal(calls,2,'both owners are contacted once, with no retry on a permanent refusal');
  }
  let mixedCalls=0;
  const mixed:typeof fetch=async(input)=>{
    mixedCalls++;
    if(String(input).endsWith('/personal-contacts')){
      await new Promise(resolve=>setTimeout(resolve,10));return new Response(null,{status:403});
    }
    return new Response(null,{status:503});
  };
  await assert.rejects(retryPersonalContact(endpoints,lease().admission,'anna',undefined,mixed),
    (error:unknown)=>error instanceof PersonalProvisionUnavailable&&error.code==='denied');
  assert.equal(mixedCalls,2,'a fast temporary error must not hide a slower refusal');
  const {admission,controller}=lease();let calls=0;
  const revoked:typeof fetch=async()=>{calls++;controller.abort();return new Response(null,{status:503});};
  await assert.rejects(retryPersonalContact(endpoints,admission,'anna',undefined,revoked));
  assert.ok(calls<=2,'revoked access must not start another attempt');
});
