import type { VoiceBehaviorContext, VoiceIdentity } from './voice-behavior.ts';
import type { VoiceTone,VoicePace } from './voice-delivery.ts';
import { SpeechForbiddenError } from './providers/types.ts';

export type RecipeRef=Readonly<{id:string;version:number}>;
export type VoiceEffect='hum'|'thinking'|'short_laugh'|'laugh'|'sigh';
export type AppliedDelivery=Readonly<{requested:VoiceTone;allowed:VoiceTone;applied:string;recipeVersion?:number;reason?:'policy'|'unsupported'|'after_laugh'}>;
export type VoiceCapabilities=Readonly<{revision:string;identity:VoiceIdentity;
  toneRecipes:Readonly<Partial<Record<VoiceTone,RecipeRef>>>;
  paces:readonly VoicePace[];
  spokenInterruption?:boolean;
  plainVerbalClips?:boolean;
  realtimeReply?:Readonly<{expressiveness:number;paces:readonly VoicePace[]}>;
  offlineEffectRecipes:Readonly<Partial<Record<VoiceEffect,RecipeRef>>>;
}>;
// Live delivery only. The revision is also used to identify recorded assets, whose recipes are unchanged.
const tatianaReply=Object.freeze({
  expressiveness:3, paces:Object.freeze(['normal','slow'] as const),
});
export const isSmilingTone=(tone:VoiceTone)=>tone==='amused'||tone==='playful';
const ref=(id:string,version=1):RecipeRef=>Object.freeze({id,version});

/** This is a tested identity registry, not feature detection from a provider brand. */
export function getVoiceCapabilities(identity:VoiceIdentity):VoiceCapabilities {
  const knownLanguage=['auto','ru','en'].includes(identity.language);
  const grok=knownLanguage&&identity.provider==='grok'&&identity.model==='grok-voice-tts';
  const carina=grok&&identity.voice.toLowerCase()==='carina';
  const liora=grok&&identity.voice.toLowerCase()==='liora';
  const gemini=knownLanguage&&identity.provider==='openrouter'&&identity.model==='google/gemini-3.8-flash-lite-tts'&&['Sulafat','Achernar'].includes(identity.voice);
  const tatiana=knownLanguage&&identity.provider==='mistral'&&identity.model==='voxtral-mini-tts-3-0'&&identity.voice==='voice_3132';
  const toneRecipes:Partial<Record<VoiceTone,RecipeRef>>=carina||liora?
    {warm:ref('grok.soft'),empathetic:ref('grok.soft'),...(liora&&{happy:ref('grok.emphasis'),surprised:ref('grok.emphasis')})}:
    gemini?{warm:ref('gemini.warm'),empathetic:ref('gemini.empathetic'),curious:ref('gemini.curious'),amused:ref('gemini.amused')}:
    tatiana?{warm:ref('mistral.warm',3),empathetic:ref('mistral.empathetic'),curious:ref('mistral.curious',3),amused:ref('mistral.amused',3),
      happy:ref('mistral.happy',3),surprised:ref('mistral.surprised',3),playful:ref('mistral.playful',3)}:{};
  const offlineEffectRecipes:Partial<Record<VoiceEffect,RecipeRef>>=carina||liora?
    {hum:ref('grok.soft'),...(liora&&{laugh:ref('grok.laugh')}),thinking:ref('grok.soft'),short_laugh:ref('grok.chuckle'),sigh:ref('grok.sigh')}:
    gemini?{hum:ref('gemini.hum'),thinking:ref('gemini.hum'),short_laugh:ref('gemini.chuckle'),sigh:ref('gemini.sigh')}:
    tatiana?{hum:ref('mistral.ugu'),thinking:ref('mistral.um'),short_laugh:ref('mistral.chuckle',2),laugh:ref('mistral.laugh',2),sigh:ref('mistral.sigh')}:{};
  return Object.freeze({revision:liora?'liora-1':carina?'carina-1':gemini?'gemini-1':tatiana?'tatiana-5':'ordinary-1',identity:Object.freeze({...identity}),
    paces:Object.freeze(tatiana?['normal','fast','slow'] as const:['normal'] as const),
    ...(tatiana||liora?{spokenInterruption:true}:{}),
    ...(liora&&{plainVerbalClips:true}),
    ...(tatiana&&{realtimeReply:tatianaReply}),
    toneRecipes:Object.freeze(toneRecipes),offlineEffectRecipes:Object.freeze(offlineEffectRecipes)});
}

export function replyPaces(capabilities:VoiceCapabilities,allowed:readonly VoicePace[]){
  const live=capabilities.realtimeReply;
  return live ? allowed.filter(pace=>live.paces.includes(pace)) : allowed;
}

export function resolvePace(capabilities:VoiceCapabilities,requested:VoicePace='normal',behavior?:VoiceBehaviorContext){
  if(behavior&&!behavior.policy.allowedPaces.includes(requested))return {requested,applied:'normal' as VoicePace,reason:'policy'};
  if(!capabilities.paces.includes(requested))return {requested,applied:'normal' as VoicePace,reason:'unsupported'};
  return {requested,applied:requested,reason:'none'};
}

/** Exact versioned recipes own native configuration; effect recipes do not inherit tone strength. */
export function mistralExpressiveness(recipe:RecipeRef|undefined){
  return recipe&&(recipe.version===3&&/^mistral\.(warm|curious|amused|happy|surprised|playful)$/.test(recipe.id)||['mistral.chuckle','mistral.laugh'].includes(recipe.id)&&recipe.version===2)?4:undefined;
}
export function resolveDelivery(capabilities:VoiceCapabilities,requested:VoiceTone='neutral',behavior?:VoiceBehaviorContext,afterLaugh=false):AppliedDelivery {
  const allowed=behavior&&!behavior.policy.allowedTones.includes(requested)?
    behavior.policy.allowedTones.includes('neutral')?'neutral':behavior.policy.allowedTones[0]??'neutral':requested;
  if(afterLaugh && capabilities.offlineEffectRecipes.laugh && isSmilingTone(allowed)){
    // Keep the words and smile in the delivery, without asking the synthesizer to laugh again.
    const warm=(!behavior||behavior.policy.allowedTones.includes('warm')) && capabilities.toneRecipes.warm;
    return Object.freeze({requested,allowed:warm?'warm':'neutral',applied:warm?warm.id:'ordinary',
      ...(warm&&{recipeVersion:warm.version}),reason:'after_laugh' as const});
  }
  const recipe=capabilities.toneRecipes[allowed];
  return Object.freeze({requested,allowed,applied:recipe?.id??'ordinary',...(recipe&&{recipeVersion:recipe.version}),
    ...(allowed!==requested?{reason:'policy' as const}:!recipe&&allowed!=='neutral'?{reason:'unsupported' as const}:{})});
}

/** Remove only known executable control delimiters, leaving their literal names and other content intact. */
export function plainSpeechText(provider:string,text:string) {
  if(provider==='mistral')return text.replace(/[\[\]]/g,'');
  if(!['grok','openrouter','alibaba','fish'].includes(provider))return text;
  return text.replace(/\[\/?(chuckle|laugh|laughter|sigh|gasp|hum|cough|breath|clear_throat)\]/gi,'$1')
    .replace(/<\/?(soft|whisper|chuckle|laugh|sigh|gasp|hum|emphasis|slow|fast|loud|build-intensity|decrease-intensity|higher-pitch|lower-pitch|sing-song|singing)>/gi,'$1');
}
export function renderNativeRecipe(capabilities:VoiceCapabilities,recipe:RecipeRef,text:string):string {
  const available=[...Object.values(capabilities.toneRecipes),...Object.values(capabilities.offlineEffectRecipes)];
  if(!available.some(r=>r?.id===recipe.id&&r.version===recipe.version))throw new Error('unsupported TTS recipe');
  const literal=plainSpeechText(capabilities.identity.provider,text);
  switch(recipe.id){
    case 'grok.soft':return `<soft>${literal||'М-м.'}</soft>`;
    case 'grok.laugh':return '[laugh]';
    case 'grok.emphasis':return '<emphasis>'+literal+'</emphasis>';
    case 'grok.chuckle':return '[chuckle]';
    case 'grok.sigh':return '[sigh]';
    case 'gemini.chuckle':return '<chuckle>';
    case 'gemini.sigh':return '<sigh>';
    case 'gemini.hum':return literal||'М-м.';
    case 'mistral.warm':return '[emotion=warm]'+literal;
    case 'mistral.empathetic':return '[emotion=warm]'+literal;
    case 'mistral.curious':return '[emotion=curious]'+literal;
    case 'mistral.amused':return '[emotion=amused]'+literal;
    case 'mistral.happy':return '[emotion=happy]'+literal;
    case 'mistral.surprised':return '[emotion=surprised]'+literal;
    case 'mistral.playful':return '[emotion=playful]'+literal;
    case 'mistral.ugu':return '[emotion=warm]'+(literal||'Угу.');
    case 'mistral.um':return '[um]';
    case 'mistral.chuckle':return '[chuckle]';
    case 'mistral.laugh':return '[laugh hard]';
    case 'mistral.sigh':return '[sigh]';
    default:return literal;
  }
}
export function normalizeSpeechError(error:unknown):'unsupported'|'invalid_audio'|'timeout'|'rate_limit'|'funding'|'forbidden'|'unavailable'|'canceled' {
  if(error instanceof SpeechForbiddenError)return 'forbidden';
  if(error instanceof Error&&error.name==='AbortError')return 'canceled';
  const message=error instanceof Error?error.message:String(error);
  if(/unsupported/i.test(message))return 'unsupported';
  if(/402|funding|credit|balance reservation/i.test(message))return 'funding';
  if(/429|rate.limit/i.test(message))return 'rate_limit';
  if(/timeout|timed.out/i.test(message))return 'timeout';
  if(/PCM|invalid.audio|audio.format|empty.*audio/i.test(message))return 'invalid_audio';
  return 'unavailable';
}
