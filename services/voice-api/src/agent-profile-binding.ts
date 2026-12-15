import type { Config } from './config.ts';
import { createVoiceBehavior } from './voice-behavior.ts';
import { readAgentProfile, type AgentProfileCard, type ProfileEndpoint } from './profile-client.ts';
import type { ProductAdmission, ProductScope } from './product-access.ts';

/** Product-owned settings. The browser never supplies the endpoint, identity or revision. */
export type AgentProfileBinding = Readonly<{
  endpoint:ProfileEndpoint; baseRevision:number; audience:'private'|'group';
  variantId?:string; variantRevision?:number;
  /** Optional product-owned role and Jev contexts; unknown professions fail closed. */
  rolesByProfession?:ReadonlyMap<string,Readonly<{
    role:string; reactionContexts:readonly ('friend'|'teacher'|'diplomat')[];
  }>>;
  /** The product must abort on card/variant revocation, visibility changes or loss of the authority feed. */
  lease:Readonly<{signal:AbortSignal;current:()=>boolean}>;
}>;
export type AgentProfilePolicy = (scope:ProductScope,personaId:string,characterId:string)=>AgentProfileBinding|null;

export async function bindAgentProfile(config:Config,admission:ProductAdmission,characterId:string,
  binding:AgentProfileBinding,signal?:AbortSignal):Promise<{config:Config;validate:(signal:AbortSignal)=>Promise<void>}> {
  const selection={characterId,baseRevision:binding.baseRevision,
    ...(binding.variantId===undefined?{}:{variantId:binding.variantId}),
    ...(binding.variantRevision===undefined?{}:{variantRevision:binding.variantRevision})};
  if(!(binding.lease?.signal instanceof AbortSignal)||typeof binding.lease.current!=='function')throw new Error('Character authority unavailable');
  const current=()=>{try{return admission.current()&&!binding.lease.signal.aborted&&binding.lease.current()===true;}catch{return false;}};
  if(!current())throw new Error('Character authority unavailable');
  const bounded:ProductAdmission={scope:admission.scope,signal:AbortSignal.any([admission.signal,binding.lease.signal]),current};
  const card=await readAgentProfile(binding.endpoint,bounded,selection,binding.audience,signal);
  const pinned=JSON.stringify(card);
  const behavior=config.VOICE_BEHAVIOR;
  if(!behavior)throw new Error('Configured voice behavior required');
  // Legacy mode does not pass the same character policy to GLM and Jev.
  if(config.VOICE_EXPRESSION_MODE!=='pilot')throw new Error('Coordinated voice behavior required');
  // Only service-validated enumerations and an explicit, product-owned role enter
  // instructions. Remote profession is a lookup key, never an instruction.
  const instructions=config.ASSISTANT_INSTRUCTIONS+'\nCharacter speaking preferences (style only): '+JSON.stringify(card.tone)+'.';
  const mappedRole=binding.rolesByProfession?.get(card.profession);
  if(binding.rolesByProfession&&(!mappedRole||typeof mappedRole.role!=='string'||!mappedRole.role.trim()||
    mappedRole.role.length>512||!Array.isArray(mappedRole.reactionContexts)))
    throw new Error('Character role unavailable');
  const policy=behavior.legacy&&mappedRole===undefined?undefined:{...behavior.policy,
    ...(mappedRole===undefined?{}:{role:mappedRole.role}),allowedTones:[...behavior.policy.allowedTones],
    allowedReactions:[...behavior.policy.allowedReactions],allowedPaces:[...behavior.policy.allowedPaces],
    reactionContexts:[...(mappedRole?.reactionContexts??behavior.policy.reactionContexts)]};
  const resolved=createVoiceBehavior({instructions,behavior:policy,voice:behavior.voice,packId:behavior.packId});
  if(resolved.reason==='context_too_large')throw new Error('Character settings exceed voice context');
  const voiceConfig:Config={...config,ASSISTANT_INSTRUCTIONS:instructions,VOICE_BEHAVIOR:resolved,
    // A speculative request must not run ahead of the version/authorization check.
    VOICE_PREEMPTIVE:'off'};
  return {config:voiceConfig,async validate(turnSignal){
    const updated:AgentProfileCard=await readAgentProfile(binding.endpoint,bounded,selection,binding.audience,turnSignal);
    if(JSON.stringify(updated)!==pinned||turnSignal.aborted||!current())throw new Error('Character no longer available');
  }};
}
