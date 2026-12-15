import {MAX_UTTERANCE_CHARS,MAX_VOICE_MESSAGE_BYTES} from '@voice/voice-protocol';
import {WebSocket} from 'ws';
import {z} from 'zod';
import {speakerEvidenceSchema} from './speaker-routing.ts';
const base={v:z.literal(1),callId:z.string().min(1).max(100),seq:z.number().int().positive(),audioMs:z.number().finite().nonnegative()};
const uid={utteranceId:z.number().int().nonnegative()};
export const voiceEventSchema=z.discriminatedUnion('type',[
 z.object({...base,type:z.literal('ready'),model:z.literal('smart-turn-v3.2-cpu')}).strict(),
 z.object({...base,...uid,acousticCue:z.literal('laughter').optional(),type:z.literal('vad'),phase:z.enum(['start','activity','stop'])}).strict(),
 z.object({...base,...uid,type:z.literal('transcript'),text:z.string().max(MAX_UTTERANCE_CHARS),stable:z.boolean(),confidence:z.number().min(0).max(1).nullable(),startMs:z.number().finite().nonnegative().nullable(),endMs:z.number().finite().nonnegative().nullable()}).strict(),
 z.object({...base,...uid,speakerEvidence:speakerEvidenceSchema.optional(),acousticCue:z.literal('laughter').optional(),type:z.literal('endpoint'),text:z.string().max(MAX_UTTERANCE_CHARS),reason:z.enum(['smart_turn','watchdog'])}).strict(),
 z.object({...base,...uid,acousticCue:z.literal('laughter').optional(),cueStartMs:z.number().finite().nonnegative().optional(),type:z.literal('empty_turn')}).strict(),
 z.object({...base,type:z.literal('metric'),name:z.enum(['smart_turn_ms','input_clipping']),value:z.number().finite()}).strict(),
 z.object({...base,type:z.literal('error'),code:z.enum(['stt','model','protocol','overload']),message:z.string().max(2000)}).strict(),
]);
const boundarySchema=z.object({
 review:z.enum(['ordinary','excluded','pending','error','incomplete','shadow','accepted','superseded']).optional(),
 reviewMs:z.number().int().nonnegative().safe().optional(),inputEpoch:z.number().int().nonnegative().safe(),revision:z.number().int().nonnegative().safe(),endSample:z.number().int().nonnegative().safe().nullable()}).strict();
export type VoiceEvent=z.infer<typeof voiceEventSchema> & {boundary?:z.infer<typeof boundarySchema>};
export const hypothesisSchema=z.object({...base,v:z.literal(2),...uid,type:z.literal('hypothesis'),inputEpoch:z.number().int().nonnegative(),revision:z.number().int().nonnegative(),text:z.string().max(MAX_UTTERANCE_CHARS),full:z.boolean(),stablePrefix:z.string().max(MAX_UTTERANCE_CHARS),startMs:z.number().finite().nonnegative().nullable(),endMs:z.number().finite().nonnegative().nullable()}).strict();
export type VoiceHypothesis=z.infer<typeof hypothesisSchema>;
export interface VoiceInput {readonly version?:1|2|3;readonly capabilities?:{stableHypothesisV1:boolean;alignPlaybackV1:boolean;speakerDiarizationV1?:boolean};sendAudio(pcm:Buffer,startSample?:number):void;mute(value:boolean):void;close():void}
export type VoiceInputOptions={earlyReview?:'off'|'shadow'|'active';diarization?:boolean;liveLaughter?:boolean;acousticCues?:boolean;callId:string;sampleRate:24000;terms:string[];signal:AbortSignal;onEvent:(event:VoiceEvent)=>void;onHypothesis?:(event:VoiceHypothesis)=>void;url:string;token:string;onTrace?:(name:string,detail:Record<string,string|number>)=>void};
const capabilitiesSchema=z.object({stableHypothesisV1:z.boolean(),alignPlaybackV1:z.boolean(),speakerDiarizationV1:z.boolean().optional()}).strict();
const v2ReadySchema=z.object({...base,v:z.literal(2),type:z.literal('ready'),model:z.literal('smart-turn-v3.2-cpu'),capabilities:capabilitiesSchema}).strict();
export function connectPipecat(o:VoiceInputOptions):Promise<VoiceInput>{
 return new Promise((resolve,reject)=>{
  if(o.signal.aborted){reject(new Error('Call ended'));return;}
  let ws:WebSocket,ready=false,closed=false,seq=0,version:1|2|3=2,attempt=0;
  let inputStarted:number|undefined,inputFrames=0,inputBytes=0;
  let capabilities:z.infer<typeof capabilitiesSchema>|undefined;
  const timer=setTimeout(()=>fail('Локальный речевой движок не готов.'),8000);
  const retire=(socket:WebSocket)=>{socket.removeAllListeners();socket.on('error',()=>{});socket.close();setTimeout(()=>socket.terminate(),500).unref();};
  const close=()=>{if(closed)return;closed=true;clearTimeout(timer);o.signal.removeEventListener('abort',abort);if(ws)retire(ws);};
  const fail=(message:string,code:'protocol'|'overload'='protocol')=>{
   if(closed)return;
   if(ready)o.onEvent({v:1,callId:o.callId,seq:++seq,audioMs:0,type:'error',code,message});
   else reject(new Error(message));
   close();
  };
  const abort=()=>{if(!ready)reject(new Error('Call ended'));close();};
  o.signal.addEventListener('abort',abort,{once:true});
  const connect=(legacy:boolean)=>{
   version=legacy?1:2;const id=++attempt;
   ws=new WebSocket(o.url,legacy?[]:['voice-input.v2','voice-input.v3'],{headers:{Authorization:`Bearer ${o.token}`},handshakeTimeout:3000,maxPayload:MAX_VOICE_MESSAGE_BYTES});
   const socket=ws;
   // An old sidecar does not acknowledge the subprotocol. Retry exactly once,
   // before sending start or audio; keep the original overall ready deadline.
   const fallback=()=>{if(closed||ready||legacy||id!==attempt)return;if(o.diarization){fail('Пилот говорящих требует новый речевой движок.');return;}retire(socket);o.onTrace?.('voice.protocol_fallback',{version:1});connect(true);};
   socket.on('upgrade',response=>{if(!legacy&&!response.headers['sec-websocket-protocol'])fallback();});
   socket.on('open',()=>{
    if(closed||id!==attempt)return;
    if(socket.protocol==='voice-input.v3')version=3;
    o.onTrace?.('voice.version',{version});
    socket.send(JSON.stringify({v:version,type:'start',callId:o.callId,sampleRate:o.sampleRate,keyterms:o.terms.slice(0,50),...(version===3&&!o.diarization&&o.earlyReview&&o.earlyReview!=='off'&&{earlyReview:o.earlyReview}),...(o.diarization&&{diarization:true}),...(o.acousticCues&&{acousticCues:true}),...(o.liveLaughter&&{liveLaughter:true})}));
   });
   socket.on('message',raw=>{
    if(closed||id!==attempt)return;
    try{
     const data=JSON.parse(raw.toString());
     if(data.v!==version)throw new Error('Version mismatch');
     if(version>=2&&data.type==='hypothesis'){
      const event=hypothesisSchema.parse({...data,v:2});
      if(!ready||!capabilities?.stableHypothesisV1||event.callId!==o.callId)throw new Error('Unnegotiated hypothesis');
      if(event.seq<=seq)return;
      if(event.seq!==seq+1)o.onTrace?.('voice.sequence_gap',{previous:seq,seq:event.seq});
      seq=event.seq;o.onHypothesis?.(event);return;
     }
     let event:VoiceEvent;
     if(version>=2){
      if(data.type==='ready'){const parsed=v2ReadySchema.parse({...data,v:2});capabilities=parsed.capabilities;const {capabilities:_,...common}=parsed;event=voiceEventSchema.parse({...common,v:1});}
      else if(version===3&&data.type==='endpoint'){
       const {boundary,...common}=data;
       const timing=boundarySchema.parse(boundary);
       if(timing.endSample!==null&&timing.endSample>common.audioMs*24+12)throw new Error('Future boundary');
       event={...voiceEventSchema.parse({...common,v:1}),boundary:timing};
      }else event=voiceEventSchema.parse({...data,v:1});
     }else event=voiceEventSchema.parse(data);
     if(event.callId!==o.callId)throw new Error('Foreign call');
     if(event.seq<=seq){o.onTrace?.('voice.sequence_replay',{seq:event.seq});return;}
     if(seq&&event.seq!==seq+1)o.onTrace?.('voice.sequence_gap',{previous:seq,seq:event.seq});
     seq=event.seq;
     if(event.type==='error'&&!ready){fail(event.message);return;}
     if(event.type==='ready'&&!ready){if(o.diarization&&!capabilities?.speakerDiarizationV1){fail('Речевой движок не поддерживает диаризацию Grok.');return;}ready=true;clearTimeout(timer);resolve({version,capabilities,
      sendAudio(pcm,startSample){
       if(closed)return;
       inputStarted??=performance.now();
       const bufferedBytes=socket.bufferedAmount;
       const detail={bytes:pcm.length,bufferedBytes,version,frames:inputFrames,audioMs:inputBytes/48,elapsedMs:Math.round(performance.now()-inputStarted)};
       if(pcm.length%2||pcm.length>131072){
        o.onTrace?.('voice.input_rejected',{reason:pcm.length%2?'unaligned_pcm':'oversized_pcm',...detail});
        fail('Неверный размер аудиопакета. Перезапустите звонок.');return;
       }
       if(bufferedBytes>262144){
        o.onTrace?.('voice.input_rejected',{reason:'transport_backpressure',...detail});
        fail('Перегрузка аудиоканала. Повторите звонок.','overload');return;
       }
       inputFrames++;inputBytes+=pcm.length;
       socket.send(version>=2&&startSample!==undefined?JSON.stringify({v:version,type:'input_audio',startSample,pcm:pcm.toString('base64')}):pcm);
      },
      mute(muted){if(!closed)socket.send(JSON.stringify({v:version,type:'mute',muted}));},close});
     }
     o.onEvent(event);
    }catch{fail('Некорректное сообщение речевого движка.');}
   });
   socket.on('error',()=>{if(id===attempt)fail('Локальный речевой движок недоступен.');});
   socket.on('close',()=>{if(id===attempt)fail('Соединение с речевым движком закрыто.');});
  };
  connect(false);
 });
}
