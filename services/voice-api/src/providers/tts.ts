import type { Config } from '../config.ts';
import { openSpeech as alibabaSpeech } from './qwen.ts';
import { openSpeech as openrouterSpeech, speechInstruction } from './openrouter.ts';
import { openSpeech as yandexSpeech } from './yandex.ts';
import { openSpeech as zonosSpeech, zonosOrigin } from './zonos.ts';
import { openSpeech as fishSpeech } from './fish.ts';
import { openSpeech as grokSpeech, grokSpeechSettings } from './grok-tts.ts';
import { openMistralSpeech, mistralSpeechControls, mistralTtsModel, mistralTtsUrl } from './mistral-tts.ts';
import { openMistralHttpSpeech, prepareMistralSpeech,type PreconnectStatus } from './mistral-http-tts.ts';
import type { SpeechOptions } from './types.ts';
import { getVoiceCapabilities,resolveDelivery,renderNativeRecipe,normalizeSpeechError,type RecipeRef,type AppliedDelivery } from '../voice-capabilities.ts';
import { deliveryInstruction } from '../voice-delivery.ts';
import { quotaGroup,ttsBudgetLimits } from './tts-budget.ts';
type Transport = {fetcher:typeof fetch; googleRoute?:'google-vertex/global'|'google-ai-studio'};
function providerSettings(config:Config,transport?:Transport) {
  if(config.TTS_PROVIDER==='grok') {
    const settings = grokSpeechSettings(config);
    return { name:'Grok',configured:Boolean(config.XAI_API_KEY),instruction:undefined,key:config.XAI_API_KEY,
      model:'grok-voice-tts',voice:config.GROK_TTS_VOICE,url:'https://api.x.ai/v1/tts',cacheKey:JSON.stringify(settings),
      openSpeech:(options:SpeechOptions)=>grokSpeech(options,settings,transport?.fetcher) };
  }
  if(config.TTS_PROVIDER==='mistral') return {name:'Mistral Voxtral Realtime', configured:Boolean(config.MISTRAL_API_KEY),
    instruction:undefined, key:config.MISTRAL_API_KEY, model:mistralTtsModel, voice:config.MISTRAL_TTS_VOICE,
    url:mistralTtsUrl, cacheKey:'float32le-to-pcm16le-v1', openSpeech:(options:SpeechOptions)=>{
      const controls = mistralSpeechControls(options);
      return controls.conversation ? openMistralHttpSpeech(options, controls) : openMistralSpeech(options, controls);
    }};
  if(config.TTS_PROVIDER==='fish') return {name:'Fish Audio', configured:Boolean(config.FISH_API_KEY && config.FISH_VOICE_ID), instruction:undefined, key:config.FISH_API_KEY, model:config.FISH_TTS_MODEL, voice:config.FISH_VOICE_ID, url:'https://api.fish.audio/v1/tts', openSpeech:fishSpeech};
  if(config.TTS_PROVIDER==='zonos') return {name:'Zonos', configured:true, instruction:undefined, key:'', model:'ZONOS3-Mini', voice:config.ZONOS_VOICE, url:zonosOrigin+'/v2/generate', openSpeech:zonosSpeech};
  if(config.TTS_PROVIDER==='yandex')return {name:'Yandex SpeechKit',instruction:config.YANDEX_TTS_ROLE,configured:Boolean(config.YANDEX_API_KEY),key:config.YANDEX_API_KEY,model:config.YANDEX_TTS_MODEL,voice:config.YANDEX_TTS_VOICE,url:'https://tts.api.cloud.yandex.net/tts/v3/utteranceSynthesis',openSpeech:yandexSpeech};
  return config.TTS_PROVIDER==='openrouter'
    ? {name:'OpenRouter',instruction:speechInstruction(config.OPENROUTER_TTS_MODEL, config.OPENROUTER_TTS_INSTRUCTION),configured:Boolean(config.OPENROUTER_API_KEY),key:config.OPENROUTER_API_KEY,model:config.OPENROUTER_TTS_MODEL,voice:config.OPENROUTER_TTS_VOICE,url:'https://openrouter.ai/api/v1/audio/speech',openSpeech:(options:SpeechOptions)=>openrouterSpeech(options,transport?.fetcher,transport?.googleRoute)}
    : {name:'Alibaba',instruction:undefined,configured:Boolean(config.DASHSCOPE_API_KEY),key:config.DASHSCOPE_API_KEY,model:config.QWEN_TTS_MODEL,voice:config.QWEN_TTS_VOICE,url:config.QWEN_TTS_URL,openSpeech:alibabaSpeech};
}

export function ttsProvider(config:Config,transport?:Transport) {
  const provider=providerSettings(config,transport);
  const budget=ttsBudgetLimits(config);
  const identity={provider:config.TTS_PROVIDER,model:provider.model,voice:provider.voice,language:config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto'};
  const capabilities=getVoiceCapabilities(identity);
  const behavior=config.VOICE_EXPRESSION_MODE==='pilot'?config.VOICE_BEHAVIOR:undefined;
  const openSpeech=async(options:SpeechOptions)=>{
    const actual=getVoiceCapabilities({...identity,model:options.model,voice:options.voice,language:options.language??identity.language});
    const delivery:AppliedDelivery=options.nativeRecipe?{requested:options.tone??'neutral',allowed:'neutral',applied:options.nativeRecipe.id,recipeVersion:options.nativeRecipe.version}:
      resolveDelivery(actual,options.tone,options.behavior??behavior,options.conversationReply && options.afterLaugh);
    const applied=new Set<number>();
    const baseInstruction=options.tone!==undefined?provider.instruction:options.instruction??provider.instruction;
    let instruction=options.nativeRecipe?options.instruction??provider.instruction:
      deliveryInstruction(baseInstruction,delivery.applied==='ordinary'?undefined:delivery.allowed);
    if(behavior){
      instruction=options.nativeRecipe?options.instruction??provider.instruction:deliveryInstruction(provider.instruction,delivery.applied==='ordinary'?undefined:delivery.allowed);
      if(config.TTS_PROVIDER!=='grok')instruction=(instruction?instruction+' ':'')+`Use a ${behavior.policy.register} speech register, restrained intonation and short natural pauses. Read only the supplied text.`;
    }
    try{
      const speech=await provider.openSpeech({...options,behavior:options.behavior??behavior,instruction,delivery,language:options.language??identity.language,
        quota:{group:quotaGroup(options.url,config.TTS_QUOTA_GROUP),maxConcurrent:budget.maxConcurrent,...(options.quota?.kind&&{kind:options.quota.kind})},
        onAudio:async chunk=>{
          if(!applied.has(chunk.segmentId)){
            applied.add(chunk.segmentId);options.onDelivery?.(chunk.segmentId,delivery);
            options.trace?.('tts.delivery',{segmentId:chunk.segmentId,requestedTone:delivery.requested,allowedTone:delivery.allowed,
              recipe:delivery.applied,recipeVersion:delivery.recipeVersion??0,fallbackReason:delivery.reason??'none'});
          }
          return await options.onAudio(chunk);
        }});
      let failed=false;
      const observed=(promise:Promise<void>)=>{void promise.catch(error=>{if(!failed){failed=true;options.trace?.('tts.failure',{reason:normalizeSpeechError(error)});}});return promise;};
      return {append:(text:string)=>speech.append(text),finish:()=>observed(speech.finish()),get done(){return observed(speech.done);},close:()=>speech.close()};
    }catch(error){options.trace?.('tts.failure',{reason:normalizeSpeechError(error)});throw error;}
  };
  const prepare=config.TTS_PROVIDER==='mistral'&&config.MISTRAL_TTS_PRECONNECT==='1'&&provider.configured
    ? (turn:AbortSignal,report?:(status:PreconnectStatus)=>void)=>
      prepareMistralSpeech(turn,undefined,config.MISTRAL_TTS_PRECONNECT_MS,report) : undefined;
  return {...provider,cacheKey:config.TTS_PROVIDER==='mistral'?provider.cacheKey+':'+capabilities.revision:provider.cacheKey,capabilities,budget,openSpeech,prepare,
    async renderRecipe(recipe:RecipeRef,options:SpeechOptions,text=''){
      renderNativeRecipe(capabilities,recipe,text); // Fail before dispatch for an unknown recipe/version.
      const speech=await openSpeech({...options,tone:'neutral',nativeRecipe:recipe});
      try{speech.append(text||'Reaction');await speech.finish();}finally{speech.close();}
    },
  };
}
