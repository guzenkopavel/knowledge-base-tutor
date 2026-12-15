import { createHash } from 'node:crypto';
import { readFileSync,statSync,existsSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { z } from 'zod';
import { personaIdSchema } from '@voice/voice-protocol';
import { ttsProvider } from './providers/tts.ts';
import type { Config } from './config.ts';
import type { SpeechChunk } from './providers/types.ts';
import { reactionFamilies,type VoiceBehaviorContext } from './voice-behavior.ts';
import {voiceTones,voicePaces} from './voice-delivery.ts';
import type { RecipeRef,VoiceEffect } from './voice-capabilities.ts';

const digest=(value:string|Buffer)=>createHash('sha256').update(value).digest('hex');
const hashSchema=z.string().regex(/^[a-f\d]{64}$/);
const sceneCue=z.enum(['neutral','clarify','success','problem','feedback','surprise','compare','thinking','humor']);
const recording=z.strictObject({
  // Audition-specific use, without changing another voice's selection.
  cue:sceneCue.optional(),
  address:z.enum(['neutral','formal','familiar']).optional(),
  provider:z.string().min(1).max(64),model:z.string().min(1).max(200),voice:z.string().min(1).max(128),language:z.string().min(1).max(20),
  parametersHash:hashSchema,sourceHash:hashSchema,recipe:z.strictObject({id:z.string().min(1).max(100),version:z.number().int().min(1)}),
  file:z.string().regex(/^[a-f\d]{64}\.wav$/),sha256:hashSchema,durationMs:z.number().int().min(100).max(10000),sampleRate:z.number().int().min(8000).max(96000),
  status:z.enum(['candidate','approved','rejected']),source:z.string().min(1).max(500),reviewer:z.string().min(1).max(120).optional(),
  reviewedAt:z.string().regex(/^\d{4}-\d\d-\d\dT[\d:.]+Z$/).optional(),
}).refine(r=>r.status!=='approved'||Boolean(r.reviewer&&r.reviewedAt),'Approved audio requires a human review receipt');

const phrase = z.strictObject({
  id: personaIdSchema.refine(id => !['quiet', 'generic', '__proto__', 'constructor', 'prototype'].includes(id)),
  text: z.string().trim().min(1).max(120),
  whileListening: z.enum(['acknowledge', 'laugh']).optional(),
  waitingFallback: z.literal(true).optional(),
  vocalTag: z.enum(['chuckle', 'laugh', 'sigh', 'gasp']).optional(),
  delivery: z.string().trim().min(1).max(280).optional(),
  when: z.string().trim().min(1).max(220),
  // Selection metadata only. It must not invalidate approved audio in phraseSourceHash.
  cue: sceneCue.optional(),
  context: z.enum(['friend','teacher','diplomat','confirmed_state']).optional(),
  tone: z.enum(voiceTones).optional(),
  pace: z.enum(voicePaces).optional(),
  family:z.enum(reactionFamilies).optional(),intent:z.enum(['verbal','hum','thinking','short_laugh','laugh','sigh']).optional(),
  language:z.enum(['ru','en','multilingual','unknown']).optional(),register:z.enum(['any','neutral','formal','informal']).optional(),
  purpose:z.enum(['waiting','listening','either']).optional(),recordings:z.array(recording).max(32).optional(),
}).refine(p => !p.waitingFallback || (!p.vocalTag && !p.whileListening),
  'Для ожидания нужна нейтральная фраза после окончания речи.');
const schema = z.strictObject({ phrases: z.array(phrase).min(1).max(512) }).refine(({phrases}) =>
  new Set(phrases.map(p => p.id)).size === phrases.length && new Set(phrases.map(p => JSON.stringify([p.language,p.text]))).size === phrases.length,
  'Идентификаторы и тексты внутри набора должны быть уникальны.');
export type ReactionPhrase = z.infer<typeof phrase>;
export type ClipRecording=z.infer<typeof recording>;
export function readPack(file: string): ReactionPhrase[] {
  return schema.parse(JSON.parse(readFileSync(file, 'utf8'))).phrases;
}

export function clipPath(config: Config, text: string, instruction?: string) {
  const speaker = ttsProvider(config);
  const identity = ['pcm16-mono-v1', speaker.name, speaker.url, speaker.model, speaker.voice, instruction ?? speaker.instruction ?? '', text];
  if (speaker.cacheKey) identity.push(speaker.cacheKey);
  const id = createHash('sha256').update(JSON.stringify(identity)).digest('hex');
  return join(config.VOICE_CLIP_DIR ?? fileURLToPath(new URL('../../../projects/voice-clips/', import.meta.url)), id + '.wav');
}

export function clipRecipe(config: Config, phrase: ReactionPhrase) {
  const speaker = ttsProvider(config);
  if (config.TTS_PROVIDER === 'grok') {
    if (phrase.vocalTag === 'gasp') return;
    const nativeRecipe=phrase.vocalTag?speaker.capabilities.offlineEffectRecipes[phrase.vocalTag==='sigh'?'sigh':'short_laugh']:
      phrase.delivery?speaker.capabilities.toneRecipes.warm:undefined;
    if((phrase.vocalTag||phrase.delivery)&&!nativeRecipe)return;
    const input = phrase.vocalTag ? (phrase.vocalTag === 'sigh' ? '[sigh]' : '[chuckle]')
      : phrase.delivery ? `<soft>${phrase.text}</soft>` : phrase.text;
    return {input,instruction:undefined,path:clipPath(config,input),nativeRecipe};
  }
  if ((phrase.vocalTag || phrase.delivery) &&
      !(config.TTS_PROVIDER === 'openrouter' && speaker.model === 'google/gemini-3.8-flash-lite-tts')) return;
  const input = phrase.vocalTag ? '<' + phrase.vocalTag + '>' : phrase.text;
  const instruction = phrase.vocalTag && phrase.delivery
    ? phrase.delivery
    : [speaker.instruction, phrase.delivery].filter(Boolean).join(' ') || undefined;
  const nativeRecipe=phrase.vocalTag?speaker.capabilities.offlineEffectRecipes[phrase.vocalTag==='sigh'?'sigh':'short_laugh']:undefined;
  if(phrase.vocalTag&&!nativeRecipe)return;
  return { input, instruction, path: clipPath(config, input, instruction),nativeRecipe };
}

// The writer and reader share this fixed mono PCM16 WAV layout.
function validPcm(pcm: Buffer, rate: number) {
  return Number.isInteger(rate) && rate >= 8000 && rate <= 96000 && pcm.length >= rate / 5 &&
    pcm.length % 2 === 0 && pcm.length <= rate * 2 * 10 && pcm.some(byte => byte !== 0);
}
function wavHeader(bytes: number, rate: number) {
  const h = Buffer.alloc(44);
  h.write('RIFF'); h.writeUInt32LE(bytes + 36, 4); h.write('WAVEfmt ', 8);
  h.writeUInt32LE(16, 16); h.writeUInt16LE(1, 20); h.writeUInt16LE(1, 22);
  h.writeUInt32LE(rate, 24); h.writeUInt32LE(rate * 2, 28); h.writeUInt16LE(2, 32);
  h.writeUInt16LE(16, 34); h.write('data', 36); h.writeUInt32LE(bytes, 40);
  return h;
}
export function encodeClip(pcm: Buffer, rate: number) {
  if (!validPcm(pcm, rate)) throw new Error('Непригодная запись TTS');
  return Buffer.concat([wavHeader(pcm.length, rate), pcm]);
}
export function readClip(path: string, text: string): SpeechChunk | undefined {
  let wav: Buffer;
  try { wav = readFileSync(path); } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return;
    throw error;
  }
  return decodeClip(wav,text);
}
export function decodeClip(wav:Buffer,text:string):SpeechChunk|undefined {
  if (wav.length < 44) return;
  const sampleRate = wav.readUInt32LE(24);
  const pcm = wav.subarray(44);
  if (!validPcm(pcm, sampleRate) || !wavHeader(pcm.length, sampleRate).equals(wav.subarray(0,44))) return;
  return { pcm: pcm.toString('base64'), sampleRate, segmentId: -1, text };
}

export class ClipCache {
  private entries=new Map<string,{fingerprint:string;sha256:string;audio:SpeechChunk;bytes:number}>();private bytes=0;
  constructor(private maxBytes=64*1024*1024){}
  get stats(){return {entries:this.entries.size,bytes:this.bytes};}
  private remove(path:string){const entry=this.entries.get(path);if(entry){this.bytes-=entry.bytes;this.entries.delete(path);}}
  get(path:string,text:string,expectedHash?:string):SpeechChunk|undefined{
    try{
      const stat=statSync(path);const fingerprint=[stat.ino,stat.size,stat.mtimeMs,stat.ctimeMs].join(':');
      let entry=this.entries.get(path);
      if(entry&&entry.fingerprint!==fingerprint){this.remove(path);entry=undefined;}
      if(entry){
        if(expectedHash&&entry.sha256!==expectedHash)return;
        this.entries.delete(path);this.entries.set(path,entry);return {...entry.audio,text};
      }
      if(stat.size>1920000+44)return; // Existing WAV contract: at most 10 s, 96 kHz mono PCM16.
      const wav=readFileSync(path),sha256=digest(wav);if(expectedHash&&sha256!==expectedHash)return;
      const audio=decodeClip(wav,'');if(!audio)return;
      const bytes=audio.pcm.length*2+256;
      if(bytes<=this.maxBytes){
        while(this.bytes+bytes>this.maxBytes)this.remove(this.entries.keys().next().value!);
        this.entries.set(path,{fingerprint,sha256,audio:Object.freeze(audio),bytes});this.bytes+=bytes;
      }
      return {...audio,text};
    }catch{this.remove(path);return;}
  }
}
export const sharedClipCache=new ClipCache();
export type RecordedPhrase = ReactionPhrase & {recording?:ClipRecording; audio?: SpeechChunk;loadAudio?:()=>SpeechChunk|undefined };
export type LoadedPhrase=RecordedPhrase&{audio:SpeechChunk};
export function recordingAudio(phrase:RecordedPhrase){try{return phrase.audio??phrase.loadAudio?.();}catch{return;}}
export function phraseSourceHash(p:ReactionPhrase){return digest(JSON.stringify({id:p.id,text:p.text,when:p.when,delivery:p.delivery,vocalTag:p.vocalTag,
  family:p.family,intent:p.intent,language:p.language,register:p.register,purpose:p.purpose,whileListening:p.whileListening,waitingFallback:p.waitingFallback,context:p.context,tone:p.tone,pace:p.pace}));}
export function recordingParameters(config:Config){
  const speaker=ttsProvider(config);
  return digest(JSON.stringify({provider:config.TTS_PROVIDER,url:speaker.url,model:speaker.model,voice:speaker.voice,
    language:config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto',instruction:speaker.instruction,
    settings:speaker.cacheKey,register:config.VOICE_BEHAVIOR?.policy.register??'neutral'}));
}
export function phraseFamily(p:ReactionPhrase){return p.family??(p.vocalTag==='sigh'?'sigh':p.vocalTag?'laugh':p.waitingFallback?'thinking':'acknowledge');}
export function phraseMatchesRole(p:ReactionPhrase,policy:VoiceBehaviorContext['policy']){
  return policy.allowedReactions.includes(phraseFamily(p)) &&
    (!p.register||p.register==='any'||p.register===policy.register) &&
    (!p.context||p.context!=='confirmed_state'&&policy.reactionContexts.includes(p.context)) &&
    (!p.tone||policy.allowedTones.includes(p.tone));
}
export function generationRecipe(config:Config,p:ReactionPhrase):RecipeRef|undefined {
  const speaker=ttsProvider(config);
  if(p.intent&&p.intent!=='verbal')return speaker.capabilities.offlineEffectRecipes[p.intent as VoiceEffect];
  if(p.tone && p.tone!=='neutral')return speaker.capabilities.toneRecipes[p.tone];
  return clipRecipe(config,p)?.nativeRecipe;
}
export function newClipPath(config:Config,p:ReactionPhrase,recipe:RecipeRef={id:'ordinary',version:1}){
  return join(config.VOICE_CLIP_DIR??fileURLToPath(new URL('../../../projects/voice-clips/',import.meta.url)),
    digest(JSON.stringify(['recording-v2',recordingParameters(config),phraseSourceHash(p),recipe]))+'.wav');
}
export type PhraseReadiness={status:'ready'|'missing'|'unapproved'|'incompatible'|'role-forbidden'|'too-long';canGenerate:boolean;
  reason?:string;path?:string;recording?:ClipRecording;nativeRecipe?:RecipeRef};
export function describePhrase(config:Config,p:ReactionPhrase,verify=true,cache=sharedClipCache,offline=false):PhraseReadiness {
  const speaker=ttsProvider(config),nativeRecipe=generationRecipe(config,p);
  const effect=p.intent&&p.intent!=='verbal'||p.vocalTag||p.delivery||p.tone&&p.tone!=='neutral';
  // Some voices can read the words naturally without the catalog's optional tone or tempo.
  const verbalFallback=speaker.capabilities.plainVerbalClips && (!p.intent||p.intent==='verbal') && !p.vocalTag && !p.delivery;
  const canGenerate=Boolean(verbalFallback)||(!p.pace||speaker.capabilities.paces.includes(p.pace))&&(!effect||Boolean(nativeRecipe));
  const base={canGenerate,nativeRecipe};
  if(config.VOICE_EXPRESSION_MODE==='legacy'){
    const reviewed=[...(p.recordings??[])].reverse().find(r=>r.status!=='candidate'&&r.provider===config.TTS_PROVIDER&&r.model===speaker.model&&
      r.voice===speaker.voice&&r.language===(config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto')&&r.parametersHash===recordingParameters(config)&&r.sourceHash===phraseSourceHash(p));
    if(reviewed?.status==='rejected')return {...base,status:'unapproved',reason:'human_rejected'};
    const approved=[...(p.recordings??[])].reverse().find(r=>r.status==='approved'&&r.provider===config.TTS_PROVIDER&&r.model===speaker.model&&
      r.voice===speaker.voice&&r.language===(config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto')&&
      r.parametersHash===recordingParameters(config)&&r.sourceHash===phraseSourceHash(p));
    if(approved){
      const path=join(config.VOICE_CLIP_DIR??fileURLToPath(new URL('../../../projects/voice-clips/',import.meta.url)),approved.file);
      if(existsSync(path)&&(!verify||cache.get(path,p.text,approved.sha256)))return {...base,path,recording:approved,status:'ready'};
    }
    const recipe=clipRecipe(config,p);
    if(!recipe)return {...base,status:'incompatible',reason:'unsupported_legacy_recipe'};
    return {...base,status:existsSync(recipe.path)&&(!verify||cache.get(recipe.path,p.text))?'ready':'missing',path:recipe.path,reason:'legacy_unreviewed'};
  }
  const policy=config.VOICE_BEHAVIOR?.policy;
  if(!offline&&(!policy||!phraseMatchesRole(p,policy)))
    return {...base,status:'role-forbidden'};
  const identity=(p.recordings??[]).filter(r=>r.provider===config.TTS_PROVIDER&&r.model===speaker.model&&r.voice===speaker.voice&&
    r.language===(config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto'));
  const parametersHash=recordingParameters(config),sourceHash=phraseSourceHash(p);
  const compatible=identity.filter(r=>r.parametersHash===parametersHash&&r.sourceHash===sourceHash&&
    (!nativeRecipe||r.recipe.id===nativeRecipe.id&&r.recipe.version===nativeRecipe.version));
  const selected=[...compatible].reverse().find(r=>r.status==='approved')??compatible.at(-1);
  if(!selected)return {...base,status:p.recordings?.length?'incompatible':'unapproved',reason:p.recordings?.length?'voice_or_source_changed':'no_review_receipt'};
  const path=join(config.VOICE_CLIP_DIR??fileURLToPath(new URL('../../../projects/voice-clips/',import.meta.url)),selected.file);
  if(selected.durationMs>(policy?.maxReactionMs??1500))return {...base,path,recording:selected,status:'too-long'};
  if(!existsSync(path))return {...base,path,recording:selected,status:'missing'};
  if(verify){
    const audio=cache.get(path,p.text,selected.sha256);
    if(!audio||audio.sampleRate!==selected.sampleRate||Math.abs(Buffer.byteLength(audio.pcm,'base64')/2/audio.sampleRate*1000-selected.durationMs)>1)
      return {...base,path,recording:selected,status:'incompatible',reason:'invalid_audio_or_checksum'};
  }
  if(selected.status!=='approved')return {...base,path,recording:selected,status:'unapproved',reason:selected.status};
  return {...base,path,recording:selected,status:'ready'};
}
/** Server keeps small descriptors; PCM is decoded only for the chosen asset in a shared bounded LRU. */
export function recordedPhrases(config:Config,phrases:readonly ReactionPhrase[],cache=sharedClipCache):RecordedPhrase[]{
  return phrases.flatMap(phrase=>{
    const item=describePhrase(config,phrase,false,cache);if(item.status!=='ready'||!item.path)return [];
    return [{...phrase,...(item.recording?.cue&&{cue:item.recording.cue}),recording:item.recording,loadAudio:()=>{
      const audio=cache.get(item.path!,phrase.text,item.recording?.sha256);
      if(item.recording&&audio&&(audio.sampleRate!==item.recording.sampleRate||
        Math.abs(Buffer.byteLength(audio.pcm,'base64')/2/audio.sampleRate*1000-item.recording.durationMs)>1))return;
      return audio;
    }}];
  });
}
const SAME_CLIP_COOLDOWN = 5;
export class ReactionHistory {
  private turn = 0;
  private usage = new Map<string, { count: number; last: number }>();
  advance() { this.turn++; }
  get nextTurn() { return this.turn + 1; }
  heard(id: string, turn=this.turn) {
    const previous = this.usage.get(id);
    if (previous && previous.last >= turn) return;
    this.usage.set(id, { count: (previous?.count ?? 0) + 1, last: turn });
  }
  candidates(phrases: readonly RecordedPhrase[], turn=this.turn) {
    const recent = [...this.usage.values()].filter(item => turn - item.last <= 3);
    if (recent.length >= 2) return [];
    return phrases.filter(p => turn - (this.usage.get(p.id)?.last ?? -Infinity) > SAME_CLIP_COOLDOWN)
      .map(({audio,loadAudio, ...phrase}) => ({ ...phrase, heard: this.usage.get(phrase.id)?.count ?? 0 }))
      .sort((a,b) => a.heard - b.heard);
  }
}
