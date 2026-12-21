import { createHash } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { z } from 'zod';
import { credentialPermitted, type IntegrationService } from './integration-credentials.ts';
import type { ProductAdmission,ProductScope } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';

const id=z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/);
const memoryReceipt=z.object({user:id,persona:id,relation:id,channel:z.literal('web'),audience:z.literal('private')}).strict();
const profileReceipt=memoryReceipt.extend({tenant:id}).strict();
const hash=(value:unknown)=>createHash('sha256').update(JSON.stringify(value)).digest('hex');

export class PersonalProvisionUnavailable extends Error {
  constructor(readonly code:'denied'|'conflict'|'unavailable'){
    super('Personal memory preparation unavailable');this.name='PersonalProvisionUnavailable';
  }
}
export type PersonalProvisionEndpoints=Readonly<{memory:ProfileEndpoint;profile:ProfileEndpoint}>;
export type PersonalContact=Readonly<{characterId:string;relationId:string;channelId:'web';audience:'private';sceneId:null;branchId:'main'}>;

/** Derive a pair from server-issued scope only. It remains stable across login sessions. */
export function personalContactFor(scope:ProductScope,characterId:string):PersonalContact{
  if(scope.expiresAt<=Date.now()||!scope.subjectId||scope.channelId!=='web'||scope.audience.length!==1||
    scope.audience[0]!==scope.recipientId||!scope.actions.includes('call')||
    ![scope.applicationId,scope.tenantId,scope.subjectId,characterId].every(value=>id.safeParse(value).success))
    throw new PersonalProvisionUnavailable('denied');
  return Object.freeze({characterId,relationId:'pair.'+hash([
    scope.applicationId,scope.tenantId,scope.subjectId,characterId,'web']),
    channelId:'web',audience:'private',sceneId:null,branchId:'main'});
}

/** Prepare both owners using stable, scope-derived IDs. This function is not on
 * the voice response path and must not be used until its caller has enabled the
 * fully verified personal-memory mode. An uncertain reply is retried with the
 * same body and key; neither owner is opened more broadly on failure. */
export async function provisionPersonalContact(endpoints:PersonalProvisionEndpoints,admission:ProductAdmission,
  characterId:string,signal?:AbortSignal,request:typeof fetch=fetch):Promise<PersonalContact>{
  const {scope}=admission;
  const active=()=>!admission.signal.aborted&&!signal?.aborted&&admission.current()&&Date.now()<scope.expiresAt;
  if(!active())throw new PersonalProvisionUnavailable('denied');
  const contact=personalContactFor(scope,characterId);
  const identity=[scope.applicationId,scope.tenantId,scope.subjectId,characterId,'web'];
  const relation=contact.relationId,body={tenant:scope.tenantId,user:scope.subjectId,persona:characterId,relation};
  const invoke=async(endpoint:ProfileEndpoint,service:IntegrationService,path:string,key:string):Promise<unknown>=>{
    let url:URL;
    try{url=new URL(endpoint.baseUrl);}catch{throw new PersonalProvisionUnavailable('unavailable');}
    const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname),timeout=endpoint.timeoutMs??800;
    const permitted=()=>active()&&endpoint.applicationId===scope.applicationId&&
      credentialPermitted(endpoint.credentialAuthority,endpoint.applicationId,service,endpoint.baseUrl,endpoint.token);
    if((!local&&url.protocol!=='https:')||(local&&!['http:','https:'].includes(url.protocol))||
      url.username||url.password||url.search||url.hash||!endpoint.token||endpoint.token.length>8192||
      /[\r\n]/.test(endpoint.token)||!Number.isInteger(timeout)||timeout<1||timeout>5000||!permitted())
      throw new PersonalProvisionUnavailable('denied');
    try{
      const response=await request(url.toString().replace(/\/$/,'')+path,{method:'POST',redirect:'error',
        headers:{Authorization:'Bearer '+endpoint.token,'Content-Type':'application/json','Idempotency-Key':key,
          'X-Expected-App':scope.applicationId,'X-Expected-Tenant':scope.tenantId},body:JSON.stringify(body),
        signal:AbortSignal.any([admission.signal,AbortSignal.timeout(timeout),...(signal?[signal]:[])])});
      if(!permitted())throw new PersonalProvisionUnavailable('denied');
      if(response.status===401||response.status===403)throw new PersonalProvisionUnavailable('denied');
      if(response.status===409)throw new PersonalProvisionUnavailable('conflict');
      if(!response.ok||!response.body)throw new PersonalProvisionUnavailable('unavailable');
      const reader=response.body.getReader(),chunks:Uint8Array[]=[];let total=0;
      try{for(;;){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;
        if(total>16384){await reader.cancel();throw new PersonalProvisionUnavailable('unavailable');}chunks.push(value);}}
      finally{reader.releaseLock();}
      if(!permitted())throw new PersonalProvisionUnavailable('denied');
      return JSON.parse(Buffer.concat(chunks).toString('utf8')) as unknown;
    }catch(error){if(error instanceof PersonalProvisionUnavailable)throw error;throw new PersonalProvisionUnavailable('unavailable');}
  };
  const results=await Promise.allSettled([
    invoke(endpoints.memory,'memory','/personal-contacts','memory.'+hash(identity)),
    invoke(endpoints.profile,'user-profile','/personal-projections','profile.'+hash(identity)),
  ]);
  const failures=results.filter((result):result is PromiseRejectedResult=>result.status==='rejected').map(result=>result.reason as unknown);
  if(failures.length){
    // A faster temporary failure must not mask a slower explicit refusal by
    // the other owner and cause another preparation attempt.
    throw failures.find(error=>error instanceof PersonalProvisionUnavailable&&error.code==='denied')??
      failures.find(error=>error instanceof PersonalProvisionUnavailable&&error.code==='conflict')??failures[0];
  }
  const memory=(results[0] as PromiseFulfilledResult<unknown>).value;
  const profile=(results[1] as PromiseFulfilledResult<unknown>).value;
  const pair=memoryReceipt.safeParse(memory),projection=profileReceipt.safeParse(profile);
  if(!active()||!pair.success||!projection.success||pair.data.user!==body.user||pair.data.persona!==characterId||
    pair.data.relation!==relation||projection.data.tenant!==body.tenant||projection.data.user!==body.user||
    projection.data.persona!==characterId||projection.data.relation!==relation)
    throw new PersonalProvisionUnavailable('unavailable');
  return contact;
}

/** Recover uncertain owner replies in background preparation. Every attempt
 * uses the same server-derived intent and stops on denial or conflict. */
export async function retryPersonalContact(endpoints:PersonalProvisionEndpoints,admission:ProductAdmission,
  characterId:string,signal?:AbortSignal,request:typeof fetch=fetch):Promise<PersonalContact>{
  const cancelled=AbortSignal.any([admission.signal,...(signal?[signal]:[])]);
  const waits=[0,100,250];
  for(let attempt=0;attempt<waits.length;attempt++){
    if(cancelled.aborted||!admission.current()||Date.now()>=admission.scope.expiresAt)
      throw new PersonalProvisionUnavailable('denied');
    if(waits[attempt]){
      try{await delay(waits[attempt],undefined,{signal:cancelled});}
      catch{throw new PersonalProvisionUnavailable('denied');}
    }
    try{return await provisionPersonalContact(endpoints,admission,characterId,signal,request);}
    catch(error){
      if(!(error instanceof PersonalProvisionUnavailable)||error.code!=='unavailable'||attempt===waits.length-1)throw error;
    }
  }
  throw new PersonalProvisionUnavailable('unavailable');
}
