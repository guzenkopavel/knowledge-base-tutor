import { randomUUID } from 'node:crypto';
import { z } from 'zod';
import type { ProductAdmission } from './product-access.ts';
import { credentialPermitted, type IntegrationCredentialAuthority, type IntegrationService } from './integration-credentials.ts';

// Profile identifiers are scoped by the owning services, not by a voice name.
const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/);
const revision = z.number().int().positive().safe();
const tone = z.object({
  address:z.enum(['formal','familiar']).optional(), warmth:z.enum(['reserved','warm']).optional(),
  directness:z.enum(['gentle','direct']).optional(), register:z.enum(['business','neutral','conversational','literary']).optional(),
  length:z.enum(['compact','balanced','detailed']).optional(), reasoning:z.enum(['examples','analytical','questions']).optional(),
  pressure:z.enum(['steady','expressive']).optional(), humor:z.enum(['off','light']).optional(),
  initiative:z.enum(['wait','suggest']).optional(),
}).strict();
const version = z.object({persona_id:id,revision,visibility:z.enum(['tenant','private'])}).passthrough();
const effective = z.object({persona_id:id,base_revision:revision,variant_id:id.nullable(),
  variant_revision:revision.nullable(),card:z.object({tone,
    profession:z.string().min(1).refine(v=>[...v].length<=160)}).passthrough()}).passthrough();
const projection = z.object({profile_version:z.number().int().nonnegative().safe(),profile_snapshot:id,
  dictionary_revision:revision,expires_at:z.string().datetime({offset:true}),
  features:z.array(z.object({field:id,value:z.unknown(),use:z.string(),kind:id.optional()})).max(100),
  next_cursor:id.nullable()}).passthrough();

export type ProfileTone = z.infer<typeof tone>;
export type AgentProfileSelection = Readonly<{
  characterId:string; baseRevision:number; variantId?:string; variantRevision?:number;
}>;
export type UserProfileScope = Readonly<{
  characterId:string; relationId:string; channelId:string; audience:'private'|'group'; sceneId:string|null; branchId:string;
}>;
export type ProfileEndpoint = Readonly<{ applicationId:string; baseUrl:string; token:string; timeoutMs?:number;
  credentialAuthority:IntegrationCredentialAuthority }>;
export type AgentProfileCard = Readonly<{
  characterId:string; baseRevision:number; variantId:string|null; variantRevision:number|null;
  visibility:'tenant'|'private'; profession:string; tone:ProfileTone;
}>;
export type UserProfileRead = Readonly<{
  profileVersion:number; snapshot:string; dictionaryRevision:number; expiresAt:string;
  features:readonly Readonly<{field:string;value:unknown;use:string;kind?:string}>[]; hasMore:boolean;
  /** Opaque replay parameters stay server-side and are never sent to the model. */
  request:Readonly<Record<string,unknown>>;
}>;

/** No server response, URL, token or personal content is exposed in errors. */
export class ProfileUnavailable extends Error {
  constructor() { super('Profile unavailable or access denied'); this.name='ProfileUnavailable'; }
}
const readOwners=new WeakMap<object,string>();
function freezeJson(value:unknown):unknown {
  if(Array.isArray(value))return Object.freeze(value.map(freezeJson));
  if(value&&typeof value==='object')return Object.freeze(Object.fromEntries(Object.entries(value).map(([k,v])=>[k,freezeJson(v)])));
  return value;
}

function connection(endpoint:ProfileEndpoint, admission:ProductAdmission, service:IntegrationService, signal?:AbortSignal) {
  const url = new URL(endpoint.baseUrl);
  const local = ['127.0.0.1','localhost','[::1]'].includes(url.hostname);
  const permitted=()=>!admission.signal.aborted&&admission.scope.expiresAt>Date.now()&&admission.current()&&
    credentialPermitted(endpoint.credentialAuthority,endpoint.applicationId,service,endpoint.baseUrl,endpoint.token);
  if ((!local && url.protocol!=='https:') || (local && !['http:','https:'].includes(url.protocol)) ||
      url.username || url.password || url.search || url.hash || !endpoint.token ||
      endpoint.token.length>8192 || /[\r\n]/.test(endpoint.token) ||
      endpoint.applicationId!==admission.scope.applicationId || !permitted())
    throw new ProfileUnavailable();
  const timeout=endpoint.timeoutMs??800;
  if(!Number.isInteger(timeout)||timeout<1||timeout>5000)throw new ProfileUnavailable();
  const base=url.toString().replace(/\/$/,'');
  return async (path:string, body?:unknown):Promise<unknown> => {
    if(!permitted())throw new ProfileUnavailable();
    try {
      const response=await fetch(base+path,{method:body===undefined?'GET':'POST',redirect:'error',
        headers:{Authorization:'Bearer '+endpoint.token,'X-Companion-Tenant':admission.scope.tenantId,
          'X-Companion-User':admission.scope.subjectId??'', 'X-Expected-App':endpoint.applicationId,
          'X-Expected-Tenant':admission.scope.tenantId,...(body===undefined?{}:{'Content-Type':'application/json'})},
        ...(body===undefined?{}:{body:JSON.stringify(body)}),
        signal:AbortSignal.any([admission.signal,AbortSignal.timeout(timeout),...(signal?[signal]:[])])});
      if(!response.ok||!admission.current()||!response.body)throw new ProfileUnavailable();
      // Avoid buffering an unbounded or malicious response from an integration.
      const reader=response.body.getReader(), chunks:Uint8Array[]=[];let total=0;
      try { for(;;){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;
        if(total>131_072){await reader.cancel();throw new ProfileUnavailable();}chunks.push(value);} }
      finally {reader.releaseLock();}
      if(!permitted())throw new ProfileUnavailable();
      return JSON.parse(Buffer.concat(chunks).toString('utf8')) as unknown;
    } catch { throw new ProfileUnavailable(); }
  };
}

function validAudience(admission:ProductAdmission,audience:'private'|'group') {
  const {subjectId,recipientId,audience:members}=admission.scope;
  return Boolean(subjectId) && (audience==='private'
    ?members.length===1&&members[0]===recipientId
    :members.length>1&&new Set(members).size===members.length&&members.includes(recipientId));
}

/** A personal variant is never resolved in a group. Both reads recheck the owner. */
export async function readAgentProfile(endpoint:ProfileEndpoint,admission:ProductAdmission,
  selection:AgentProfileSelection,audience:'private'|'group',signal?:AbortSignal):Promise<AgentProfileCard> {
  try {
    id.parse(selection.characterId); revision.parse(selection.baseRevision);
    if((selection.variantId===undefined)!==(selection.variantRevision===undefined))throw new ProfileUnavailable();
    if(selection.variantId!==undefined){id.parse(selection.variantId);revision.parse(selection.variantRevision);}
    if(!validAudience(admission,audience)||(audience==='group'&&selection.variantId))throw new ProfileUnavailable();
    const request=connection(endpoint,admission,'agent-profile',signal), root='/personas/'+encodeURIComponent(selection.characterId);
    const [publication, resolved]=await Promise.all([
      request(root+'/versions/'+selection.baseRevision),
      request(root+'/resolve',{base_revision:selection.baseRevision,
        ...(selection.variantId?{variant_id:selection.variantId,expected_variant_revision:selection.variantRevision}:{})}),
    ]);
    const published=version.parse(publication);
    if(published.persona_id!==selection.characterId||published.revision!==selection.baseRevision||
      (audience==='group'&&published.visibility!=='tenant'))throw new ProfileUnavailable();
    const result=effective.parse(resolved);
    if(result.persona_id!==selection.characterId||result.base_revision!==selection.baseRevision||
      result.variant_id!==(selection.variantId??null)||result.variant_revision!==(selection.variantRevision??null)||!admission.current())
      throw new ProfileUnavailable();
    return Object.freeze({characterId:selection.characterId,baseRevision:result.base_revision,variantId:result.variant_id,
      variantRevision:result.variant_revision,visibility:published.visibility,profession:result.card.profession,
      tone:Object.freeze(result.card.tone)});
  } catch { throw new ProfileUnavailable(); }
}

/** A projection is data, never an instruction or authorization decision. */
export async function readUserProfile(endpoint:ProfileEndpoint,admission:ProductAdmission,scope:UserProfileScope,
  previous?:UserProfileRead,signal?:AbortSignal,fields?:readonly string[]):Promise<UserProfileRead> {
  try {
    id.parse(scope.characterId);id.parse(scope.relationId);id.parse(scope.channelId);id.parse(scope.branchId);
    if(scope.sceneId!==null)id.parse(scope.sceneId);
    if(!validAudience(admission,scope.audience)||scope.channelId!==admission.scope.channelId)throw new ProfileUnavailable();
    const user=id.parse(admission.scope.subjectId), tenant=id.parse(admission.scope.tenantId);
    const owner=JSON.stringify([admission.scope.applicationId,tenant,admission.scope.recipientId,user,admission.scope.contactId,
      admission.scope.channelId,[...admission.scope.audience].sort(),admission.scope.revision,scope]);
    if(previous&&readOwners.get(previous)!==owner)throw new ProfileUnavailable();
    const now=new Date().toISOString();
    // A snapshot cannot be replayed under a different subject, character or contact.
    const expected=Object.freeze({tenant,user,persona:scope.characterId,relation:scope.relationId,channel:scope.channelId,
      audience:scope.audience,scene:scope.sceneId,branch:scope.branchId});
    if(fields&&(previous||!fields.length||fields.length>100||fields.some(field=>!id.safeParse(field).success)))throw new ProfileUnavailable();
    const request=previous?.request??Object.freeze({read_id:'voice-'+randomUUID(),purpose:'direct_answer',
      scope:expected,as_of:now,known_at:now,mode:'live',...(fields&&{fields:Object.freeze([...fields])})});
    if(JSON.stringify(request.scope)!==JSON.stringify(expected))throw new ProfileUnavailable();
    const send=connection(endpoint,admission,'user-profile',signal);
    const result=projection.parse(await send('/users/'+encodeURIComponent(user)+'/views',
      {...request,...(previous?{profile_snapshot:previous.snapshot}:{})}));
    if(Date.parse(result.expires_at)<=Date.now()||!admission.current()||
      (previous&&(result.profile_snapshot!==previous.snapshot||result.dictionary_revision!==previous.dictionaryRevision||
        result.profile_version!==previous.profileVersion)))throw new ProfileUnavailable();
    // Until the dictionary is explicitly evaluated, arbitrary profile text is
    // never turned into prompts. Keep a bounded, structured result only.
    const read=Object.freeze({profileVersion:result.profile_version,snapshot:result.profile_snapshot,
      dictionaryRevision:result.dictionary_revision,expiresAt:result.expires_at,
      features:Object.freeze(result.features.map(f=>Object.freeze({field:f.field,value:freezeJson(f.value),use:f.use,
        ...(f.kind&&{kind:f.kind})}))),
      hasMore:result.next_cursor!==null,request});
    readOwners.set(read,owner);
    return read;
  } catch { throw new ProfileUnavailable(); }
}
