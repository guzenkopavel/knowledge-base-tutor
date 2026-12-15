import type { TurnDelivery } from './memory-delivery.ts';
import { createHash } from 'node:crypto';
import { z } from 'zod';
import type { ProductAdmission } from './product-access.ts';
import type { ProfileEndpoint } from './profile-client.ts';
import { credentialPermitted } from './integration-credentials.ts';

// Transport primitives only. Partial groups must not be exposed to readers:
// a durable product-owned group barrier is required before connecting these to a call.
const id=z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/);
const counter=z.number().int().min(0).max(2147483647);
const stamp=z.object({version:counter,policy_epoch:counter,branch_rev:counter}).strict();
const serviceRef=z.object({authority:z.literal('service'),id,rev:counter.positive()}).strict();
const openResponse=z.object({session_id:id,scope:z.object({tenant:id,user:id,persona:id,relation:id,channel:id,
  audience:z.enum(['private','group']),scene:id.nullable(),branch:id}).strict(),stamp,
  last_seq:counter,write_ref:id.nullable(),access:z.object({read:z.boolean(),write:z.boolean()}).strict()}).strict();
const receipt=z.object({receipt_id:id,stamp,applied:z.enum(['accepted','already_present']),seq:counter.positive(),
  source:serviceRef,area:z.enum(['relation','scene','profile'])}).strict();

export type MemoryContact=Readonly<{characterId:string;relationId:string;clientSession:string;channelId:string;
  audience:'private'|'group';sceneId:string|null;branchId:string}>;
export type MemorySession=Readonly<{sessionId:string;contact:MemoryContact;stamp:Readonly<z.infer<typeof stamp>>;
  access:Readonly<{read:boolean;write:boolean}>;lastSeq:number}>;
export type InputPart=Readonly<{index:number;count:number;eventId:string;sourceId:string;sourceRevision:number;
  turnId:string;at:string;modality:'voice'|'text';text:string}>;
export type InputReceipt=Readonly<z.infer<typeof receipt>>;

export class MemoryUnavailable extends Error {
  constructor(){super('Memory unavailable or access denied');this.name='MemoryUnavailable';}
}
type SessionSecret={owner:string;issuer:string;writeRef:string|null;minVersion:number;
  present:Map<string,InputReceipt['source']>};
const sessions=new WeakMap<MemorySession,SessionSecret>();
const digest=(value:unknown)=>createHash('sha256').update(JSON.stringify(value)).digest('hex');

// A successful fence for a different publisher cannot retire this publisher's journal.
const issuer=(endpoint:ProfileEndpoint)=>digest([endpoint.applicationId,endpoint.baseUrl,endpoint.token]);

/** Opaque keys for a product-owned journal, derived from an already opened session.
 * A subject barrier deliberately spans contacts and calls in the same product/tenant. */
export function memoryJournalKeys(admission:ProductAdmission,session:MemorySession):Readonly<{subject:string;owner:string;contact:string;manager:string}>{
  try{
    const secret=sessions.get(session);
    if(!secret||secret.owner!==owner(admission,session.contact))throw new MemoryUnavailable();
    const s=admission.scope,c=session.contact;
    return Object.freeze({subject:digest([s.applicationId,s.tenantId,s.subjectId]),owner:digest([secret.owner,session.sessionId,secret.issuer,session.stamp.policy_epoch,session.stamp.branch_rev]),
      manager:digest([s.applicationId,s.tenantId,s.subjectId,s.contactId,s.channelId,s.recipientId,
        [...s.audience].sort(),session.sessionId,secret.issuer]),
      contact:digest([s.applicationId,s.tenantId,s.subjectId,c.characterId,c.relationId,c.channelId,c.sceneId,c.branchId])});
  }catch{throw new MemoryUnavailable();}
}

function owner(admission:ProductAdmission,contact:MemoryContact):string {
  const s=admission.scope;
  if(!admission.current()||admission.signal.aborted||s.expiresAt<=Date.now()||!s.subjectId||
    contact.channelId!==s.channelId||!s.audience.includes(s.recipientId)||
    (contact.audience==='private'?(s.audience.length!==1||s.audience[0]!==s.recipientId):
      (s.audience.length<2||new Set(s.audience).size!==s.audience.length)))throw new MemoryUnavailable();
  for(const value of [s.applicationId,s.tenantId,s.subjectId,contact.characterId,contact.relationId,
    contact.clientSession,contact.channelId,contact.branchId])id.parse(value);
  if(contact.sceneId!==null)id.parse(contact.sceneId);
  return digest([s.applicationId,s.tenantId,s.subjectId,s.contactId,s.channelId,s.recipientId,
    [...s.audience].sort(),s.revision,contact.characterId,contact.relationId,contact.clientSession,
    contact.channelId,contact.audience,contact.sceneId,contact.branchId]);
}

function request(endpoint:ProfileEndpoint,admission:ProductAdmission,signal?:AbortSignal){
  let url:URL;
  try{url=new URL(endpoint.baseUrl);}catch{throw new MemoryUnavailable();}
  const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
  const timeout=endpoint.timeoutMs??800;
  if((!local&&url.protocol!=='https:')||(local&&!['http:','https:'].includes(url.protocol))||
    url.username||url.password||url.search||url.hash||!endpoint.token||endpoint.token.length>8192||
    /[\r\n]/.test(endpoint.token)||endpoint.applicationId!==admission.scope.applicationId||
    !Number.isInteger(timeout)||timeout<1||timeout>5000||!admission.current()||admission.signal.aborted||
    !credentialPermitted(endpoint.credentialAuthority,endpoint.applicationId,'memory',endpoint.baseUrl,endpoint.token))
    throw new MemoryUnavailable();
  const base=url.toString().replace(/\/$/,'');
  return async(path:string,key:string,body:unknown):Promise<unknown>=>{
    try{
      id.parse(key);
      if(!admission.current()||admission.signal.aborted||admission.scope.expiresAt<=Date.now()||
        !credentialPermitted(endpoint.credentialAuthority,endpoint.applicationId,'memory',endpoint.baseUrl,endpoint.token))
        throw new MemoryUnavailable();
      const response=await fetch(base+path,{method:'POST',redirect:'error',headers:{Authorization:'Bearer '+endpoint.token,
        'Content-Type':'application/json','Idempotency-Key':key,'X-Companion-Tenant':admission.scope.tenantId},
        body:JSON.stringify(body),signal:AbortSignal.any([admission.signal,AbortSignal.timeout(timeout),...(signal?[signal]:[])])});
      if(!response.ok||!response.body||!admission.current()||admission.signal.aborted)throw new MemoryUnavailable();
      const reader=response.body.getReader(),chunks:Uint8Array[]=[];let total=0;
      try{for(;;){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;
        if(total>131_072){await reader.cancel();throw new MemoryUnavailable();}chunks.push(value);}}
      finally{reader.releaseLock();}
      if(!admission.current()||admission.signal.aborted||admission.scope.expiresAt<=Date.now()||
        !credentialPermitted(endpoint.credentialAuthority,endpoint.applicationId,'memory',endpoint.baseUrl,endpoint.token))
        throw new MemoryUnavailable();
      return JSON.parse(Buffer.concat(chunks).toString('utf8')) as unknown;
    }catch{throw new MemoryUnavailable();}
  };
}

/** Open a server-selected, authenticated contact; voice identity never selects a user. */
export async function openMemorySession(endpoint:ProfileEndpoint,admission:ProductAdmission,contact:MemoryContact,
  intentionId:string,signal?:AbortSignal):Promise<MemorySession>{
  try{
    const identity=owner(admission,contact),subject=admission.scope.subjectId!,publisher=issuer(endpoint);
    const result=openResponse.parse(await request(endpoint,admission,signal)('/sessions',intentionId,
      {client_session:contact.clientSession,select:{user:subject,persona:contact.characterId,channel:contact.channelId,
        audience:contact.audience,...(contact.sceneId===null?{}:{scene:contact.sceneId}),branch:contact.branchId}}));
    const s=result.scope;
    if(s.tenant!==admission.scope.tenantId||s.user!==subject||s.persona!==contact.characterId||
      s.relation!==contact.relationId||s.channel!==contact.channelId||s.audience!==contact.audience||
      s.scene!==contact.sceneId||s.branch!==contact.branchId||result.access.write!==Boolean(result.write_ref)||
      publisher!==issuer(endpoint)||identity!==owner(admission,contact))throw new MemoryUnavailable();
    const session=Object.freeze({sessionId:result.session_id,contact:Object.freeze({...contact}),
      stamp:Object.freeze({...result.stamp}),access:Object.freeze({...result.access}),lastSeq:result.last_seq});
    sessions.set(session,{owner:identity,issuer:publisher,writeRef:result.write_ref,minVersion:result.stamp.version,present:new Map()});return session;
  }catch{throw new MemoryUnavailable();}
}

/** Preserve every code point, including spaces and emoji; never split a surrogate pair. */
export function splitMemoryInput(text:string):string[]{
  if(typeof text!=='string'||text.length<1||text.length>65_536)throw new Error('Unsupported input length');
  for(let i=0;i<text.length;i++){
    const n=text.charCodeAt(i);
    if(n>=0xd800&&n<=0xdbff){const next=text.charCodeAt(++i);if(!(next>=0xdc00&&next<=0xdfff))throw new Error('Invalid Unicode');}
    else if(n>=0xdc00&&n<=0xdfff)throw new Error('Invalid Unicode');
  }
  const chunks:string[]=[];let part:string[]=[];
  for(const codepoint of text){part.push(codepoint);if(part.length===16_000){chunks.push(part.join(''));part=[];}}
  if(part.length)chunks.push(part.join(''));
  return chunks;
}

/** Build immutable, repeatable event identities before any part is submitted. */
export function prepareMemoryInput(input:Readonly<{callId:string;turnId:string;sourceId:string;sourceRevision:number;
  at:string;modality:'voice'|'text';text:string}>):readonly InputPart[]{
  id.parse(input.callId);id.parse(input.turnId);id.parse(input.sourceId);counter.positive().parse(input.sourceRevision);
  if(!['voice','text'].includes(input.modality)||!Number.isFinite(Date.parse(input.at))||
    !/^\d{4}-\d\d-\d\dT/.test(input.at)||!/(?:Z|[+-]\d\d:\d\d)$/.test(input.at))throw new Error('Invalid input metadata');
  const parts=splitMemoryInput(input.text),turnId='t.'+digest([input.callId,input.turnId]);
  return Object.freeze(parts.map((text,index)=>{
    const sourceId='s.'+digest([input.callId,input.sourceId,index]);
    return Object.freeze({index,count:parts.length,eventId:'e.'+digest([sourceId,input.sourceRevision]),sourceId,
      sourceRevision:input.sourceRevision,turnId,at:input.at,modality:input.modality,text});
  }));
}

type DeliveryData={kind:'message';stage:'generated';text:string}|{kind:'turn_end'}|
  {kind:'delivery';targetIndex:number;confirmed:'shown'|'played';prefix_chars:number};
export type OutputPart=Omit<InputPart,'text'>&{agent:string;data:DeliveryData};
export type MemoryPart=InputPart|OutputPart;

/** A sealed turn is immutable. References are resolved only against earlier committed parts. */
export function prepareMemoryOutput(callId:string,agent:string,at:string,delivery:TurnDelivery):readonly OutputPart[]{
  id.parse(callId);id.parse(agent);
  const turnId='t.'+digest([callId,String(delivery.turnId)]);
  const data:DeliveryData[]=[];
  for(const entry of [delivery.reaction,delivery.answer]){
    if(!entry)continue;
    if(splitMemoryInput(entry.text).length!==1)throw new MemoryUnavailable();
    const targetIndex=data.length;
    data.push({kind:'message',stage:'generated',text:entry.text});
    for(const confirmed of ['shown','played'] as const){
      const size=entry[confirmed];
      if(!Number.isInteger(size)||size<0||size>[...entry.text].length)throw new MemoryUnavailable();
      if(size)data.push({kind:'delivery',confirmed,prefix_chars:size,targetIndex});
    }
  }
  data.push({kind:'turn_end'});
  return data.map((item,index)=>{
    const sourceId='s.'+digest([callId,'output.'+delivery.turnId,index]);
    return {sourceId,index,count:data.length,eventId:'e.'+digest([sourceId,1]),sourceRevision:1,turnId,at,agent,
      modality:delivery.modality,data:item};
  });
}

/** Submit exactly one already-persisted part. This is not a transaction over its group. */
export async function appendMemoryInput(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  part:InputPart,signal?:AbortSignal):Promise<InputReceipt>{
  return appendMemoryPart(endpoint,admission,session,part,[],signal);
}

export async function appendMemoryPart(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  part:MemoryPart,previous:readonly InputReceipt[],signal?:AbortSignal):Promise<InputReceipt>{
  try{
    const secret=sessions.get(session);
    if(!secret||secret.issuer!==issuer(endpoint)||!secret.writeRef||!session.access.write||secret.owner!==owner(admission,session.contact))throw new MemoryUnavailable();
    id.parse(part.eventId);id.parse(part.sourceId);id.parse(part.turnId);counter.positive().parse(part.sourceRevision);
    if(!Number.isInteger(part.index)||!Number.isInteger(part.count)||part.index<0||part.index>=part.count||
      part.count>('agent' in part?7:5)||!['voice','text'].includes(part.modality)||
      ('text' in part&&splitMemoryInput(part.text).length!==1))throw new MemoryUnavailable();
    let data:unknown;
    if(!('agent' in part))data={kind:'message',stage:'final_input',text:part.text};
    else if(part.data.kind==='delivery'){
      const {targetIndex,...delivery}=part.data;
      if(targetIndex>=part.index||!previous[targetIndex])throw new MemoryUnavailable();
      data={...delivery,target:previous[targetIndex].source};
    }else data=part.data;
    const body={write_ref:secret.writeRef,policy_epoch:session.stamp.policy_epoch,branch_rev:session.stamp.branch_rev,
      event:{meta:{event_id:part.eventId,turn_id:part.turnId,source_id:part.sourceId,source_rev:part.sourceRevision,
        ...('agent' in part?{speaker:part.agent,role:'agent'}:{speaker:admission.scope.subjectId!,role:'user'}),
        origin:'conversation',at:part.at,modality:part.modality},data}};
    const result=receipt.parse(await request(endpoint,admission,signal)(
      '/sessions/'+encodeURIComponent(session.sessionId)+'/events',part.eventId,body));
    if(result.source.rev!==part.sourceRevision||result.stamp.policy_epoch!==session.stamp.policy_epoch||
      result.stamp.branch_rev!==session.stamp.branch_rev||secret.owner!==owner(admission,session.contact))throw new MemoryUnavailable();
    secret.minVersion=Math.max(secret.minVersion,result.stamp.version);
    // Only confirmed input references of this open session. Never infer that a
    // generated answer is present in the conversation from its event receipt.
    if('text' in part){
      const previous=secret.present.get(result.source.id);
      if(!previous||previous.rev<result.source.rev)secret.present.set(result.source.id,Object.freeze(result.source));
      if(secret.present.size>128)secret.present.delete(secret.present.keys().next().value!);
    }
    return Object.freeze({...result,source:Object.freeze({...result.source}),stamp:Object.freeze({...result.stamp})});
  }catch{throw new MemoryUnavailable();}
}

const revocation=z.object({receipt_id:id,stamp,applied:z.literal('revoked'),session_id:id,
  source_ids:z.array(id).min(1).max(32)}).strict();

/** An owner can fence the original publisher's events even after writes have been paused. */
export async function revokeMemoryEvents(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  sourceIds:readonly string[],key:string):Promise<string>{
  try{
    const secret=sessions.get(session);
    if(!admission.scope.actions.includes('memory.manage')||!secret||secret.issuer!==issuer(endpoint)||
      secret.owner!==owner(admission,session.contact))
      throw new MemoryUnavailable();
    const ids=revocation.shape.source_ids.parse(sourceIds).sort();
    if(new Set(ids).size!==ids.length)throw new MemoryUnavailable();
    const result=revocation.parse(await request(endpoint,admission)(
      '/sessions/'+session.sessionId+'/event-revocations',key,{source_ids:ids}));
    if(result.session_id!==session.sessionId||result.source_ids.length!==ids.length||
      result.source_ids.sort().some((value,i)=>value!==ids[i])||secret.owner!==owner(admission,session.contact))
      throw new MemoryUnavailable();
    secret.minVersion=Math.max(secret.minVersion,result.stamp.version);
    secret.present.clear();
    return result.receipt_id;
  }catch{throw new MemoryUnavailable();}
}

export function formalAddressRequest(text:string):boolean{
  return /^(?:пожалуйста[, ]+)?(?:обращай(?:ся|тесь) ко мне|давай(?:те)?(?: со мной)?|прошу обращаться ко мне) на [«"“]?вы[»"”]?(?:[, ]+пожалуйста)?[.!]?$/iu.test(text.trim());
}

const commandReceipt=z.object({receipt_id:id,stamp,applied:z.literal('accepted'),area:z.literal('relation'),
  record_id:id,record_rev:counter.positive(),revised_at:z.string().datetime({offset:true})}).strict();

/** Use only the source receipt of the verified, explicit request, never inferred speech. */
export async function rememberFormalAddress(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  group:string,basis:InputReceipt,signal:AbortSignal):Promise<string>{
  try{
    const secret=sessions.get(session);
    if(!secret?.writeRef||secret.issuer!==issuer(endpoint)||secret.owner!==owner(admission,session.contact)||
      session.contact.sceneId!==null||session.contact.audience!=='private'||basis.area!=='relation'||
      basis.stamp.policy_epoch!==session.stamp.policy_epoch||basis.stamp.branch_rev!==session.stamp.branch_rev)
      throw new MemoryUnavailable();
    const result=commandReceipt.parse(await request(endpoint,admission,signal)(
      '/sessions/'+session.sessionId+'/commands','address.'+group,{
        op:'remember',area:'relation',write_ref:secret.writeRef,basis:{refs:[basis.source]},
        fact:{field:'address',value:'formal',kind:'stated_preference'},
      }));
    if(result.stamp.policy_epoch!==session.stamp.policy_epoch||result.stamp.branch_rev!==session.stamp.branch_rev||
      secret.owner!==owner(admission,session.contact))throw new MemoryUnavailable();
    secret.minVersion=Math.max(secret.minVersion,result.stamp.version);
    return result.receipt_id;
  }catch{throw new MemoryUnavailable();}
}

const expires=z.string().datetime({offset:true});
const addressSchema=z.object({
  session_id:id,turn_id:id,stamp,expires_at:expires,
  address:z.enum(['formal','familiar','conflict']).nullable(),
}).strict();
const packetSchema=z.object({
  packet_id:id,stamp,expires_at:expires,
  blocks:z.array(z.object({kind:z.string(),area:z.string().optional(),use:z.string().optional()})).max(256),
});
const inputsSchema=z.object({
  turn_id:id,packet_id:id,stamp,expires_at:expires,profile_snapshot:z.null(),dictionary_revision:z.null(),
  inputs:z.array(z.object({block_index:counter,area:z.string(),field:id,value:z.unknown(),
    qualifier:z.object({}).strict(),use:z.string()}).strict()).max(256),
}).strict();

export function addressPreference(items:readonly {field:string;value:unknown;use:string}[]){
  const values=new Set<'formal'|'familiar'>();
  for(const item of items){
    if(item.field!=='address'||item.use!=='apply_silently')continue;
    if(item.value==='formal'||item.value==='вы')values.add('formal');
    if(item.value==='familiar'||item.value==='ты')values.add('familiar');
  }
  return values.size>1?'conflict' as const:[...values][0];
}

/** No free-form Memory text, history, instructions or automatically delegated profile. */
export async function readPairPreferences(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  callId:string,turn:number,signal:AbortSignal,mode:'address'|'context'='context'){
  try{
    const secret=sessions.get(session);
    if(!secret||!session.access.read||secret.issuer!==issuer(endpoint)||secret.owner!==owner(admission,session.contact)
      ||session.contact.sceneId!==null||session.contact.audience!=='private')throw new MemoryUnavailable();
    const turn_id='t.'+digest([callId,String(turn)]);
    const post=request(endpoint,admission,signal),path='/sessions/'+session.sessionId;
    if(mode==='address'){
      const response=addressSchema.parse(await post(path+'/address-preference','addr.'+turn_id,{
        turn_id,min_version:secret.minVersion,policy_epoch:session.stamp.policy_epoch,branch_rev:session.stamp.branch_rev,
      }));
      const until=Date.parse(response.expires_at);
      if(response.session_id!==session.sessionId||response.turn_id!==turn_id||!Number.isFinite(until)||
        until<=Date.now()||signal.aborted||response.stamp.version<secret.minVersion||
        response.stamp.policy_epoch!==session.stamp.policy_epoch||response.stamp.branch_rev!==session.stamp.branch_rev||
        secret.owner!==owner(admission,session.contact)||secret.issuer!==issuer(endpoint))throw new MemoryUnavailable();
      secret.minVersion=response.stamp.version;
      return {until,address:response.address??undefined};
    }
    const packet=packetSchema.parse(await post(path+'/context','ctx.'+turn_id,{
      turn_id,purpose:'direct_answer',min_version:secret.minVersion,
      ...(secret.present.size?{already_present:[...secret.present.values()]}:{}),budget:{tokens:1024,encoding:'o200k_base'},
    }));
    const until=Date.parse(packet.expires_at);
    if(until<=Date.now()||packet.stamp.version<secret.minVersion||
      packet.stamp.policy_epoch!==session.stamp.policy_epoch||packet.stamp.branch_rev!==session.stamp.branch_rev||
      packet.blocks.some(b=>b.area==='profile'))throw new MemoryUnavailable();
    const response=inputsSchema.parse(await post(path+'/turn-inputs','in.'+turn_id,{turn_id,packet_id:packet.packet_id}));
    if(response.turn_id!==turn_id||response.packet_id!==packet.packet_id||Date.parse(response.expires_at)!==until||
      until<=Date.now()||signal.aborted||JSON.stringify(response.stamp)!==JSON.stringify(packet.stamp)||
      secret.owner!==owner(admission,session.contact)||secret.issuer!==issuer(endpoint))throw new MemoryUnavailable();
    const seen=new Set<number>();
    for(const input of response.inputs){
      const block=packet.blocks[input.block_index];
      if(!block||seen.has(input.block_index)||block.area!==input.area||block.use!==input.use||
        input.area!=='relation'||(input.use==='apply_silently'&&block.kind!=='preference'))throw new MemoryUnavailable();
      seen.add(input.block_index);
    }
    if(packet.blocks.some((b,i)=>b.use==='apply_silently'&&!seen.has(i)))throw new MemoryUnavailable();
    if(response.stamp.version<secret.minVersion)throw new MemoryUnavailable();
    secret.minVersion=response.stamp.version;
    return {until,address:addressPreference(response.inputs)};
  }catch{throw new MemoryUnavailable();}
}

const recallResult=z.object({
  stamp,clock:z.object({view:z.object({mode:z.literal('live')})}),
  hits:z.array(z.object({kind:z.string(),area:z.string(),text:z.string(),evidence:z.object({
    ref:serviceRef,speaker:id,origin:z.string(),at:z.string().datetime({offset:true}),
    recorded_at:z.string().datetime({offset:true}),citation:z.string(),excerpt:z.string(),modality:z.string(),
  })})).max(4),
});

// Direct quotations only. A matching vector, an agent's answer or an inferred
// fact is not evidence that the caller said these words.
export async function readPastQuote(endpoint:ProfileEndpoint,admission:ProductAdmission,session:MemorySession,
  topic:string,before:string,signal:AbortSignal){
  try{
    const secret=sessions.get(session);
    if(!secret||!session.access.read||session.contact.sceneId!==null||session.contact.audience!=='private'||
      secret.owner!==owner(admission,session.contact)||secret.issuer!==issuer(endpoint)||signal.aborted||
      !Number.isFinite(Date.parse(before))||!/^\p{L}[\p{L}\p{N} ]{2,79}$/u.test(topic))throw new MemoryUnavailable();
    const result=recallResult.parse(await request(endpoint,admission,signal)(
      '/sessions/'+session.sessionId+'/recall','recall.'+digest([session.sessionId,before,topic,secret.minVersion]),{
        lookup:{query:topic},purpose:'direct_answer',filters:{area:'relation',event_before:before},
        min_version:secret.minVersion,limit:4,view:{mode:'live'},
      }));
    const current=()=>!signal.aborted&&secret.owner===owner(admission,session.contact)&&secret.issuer===issuer(endpoint)&&
      result.stamp.version>=secret.minVersion&&result.stamp.policy_epoch===session.stamp.policy_epoch&&
      result.stamp.branch_rev===session.stamp.branch_rev;
    if(!current())throw new MemoryUnavailable();
    secret.minVersion=result.stamp.version;
    const words=(s:string):string[]=>s.toLowerCase().replaceAll('ё','е').match(/[\p{L}\p{N}]+/gu)??[];
    const wanted=words(topic);
    const match=result.hits.find(({kind,area,text,evidence:e})=>
      kind==='message'&&area==='relation'&&e.speaker===admission.scope.subjectId&&e.origin==='conversation'&&
      (e.modality==='voice'||e.modality==='text')&&e.citation==='quote'&&e.excerpt===text&&
      !secret.present.has(e.ref.id)&&Date.parse(e.at)<Date.parse(before)&&Date.parse(e.recorded_at)<Date.parse(before)&&
      text.length<=300&&!/[\p{C}<>\[\]{}]/u.test(text)&&wanted.every(word=>words(text).includes(word)));
    return {text:match?.text,current};
  }catch{throw new MemoryUnavailable();}
}
