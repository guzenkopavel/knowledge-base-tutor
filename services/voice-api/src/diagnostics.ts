import {TurnSummary} from './turn-summary.ts';
import { randomUUID } from 'node:crypto';

export type TraceDetail=Record<string,string|number|boolean>;
export type Trace=(event:string,detail?:TraceDetail)=>void;
type Entry={sequence:number;atMs:number;source:'server'|'browser';event:string;detail:TraceDetail};
const answerEvents=new Set(['answer.model','answer.confirmed','answer.model_query','talker.route','talker.start','talker.decision','talker.race','llm.request']);
const answerFields=new Set(['turnId','answerTurnId','answerModel','mode','status','reason','latencyMs','attempt']);

/** Local, bounded metadata journal. Never accepts provider credentials or raw audio. */
export class CallJournal {
  readonly id=randomUUID();
  private turns=new TurnSummary();
  private started=performance.now();
  private startedAt=new Date().toISOString();
  private events:Entry[]=[];private sequence=0;private dropped=0;
  private answers:Entry[]=[];
  private audio=new Map<string,{bytes:number;chunks:number;sampleRate:number}>();
  private input={frames:0,bytes:0,peak:0,lastAtMs:0};
  private lastInputLog=-1000;
  constructor(private models:Record<string,string>,private limit=2000,private redactContent=false){}
  record(source:Entry['source'],event:string,detail:TraceDetail={}) {
    this.turns.record(source,event,detail,Math.round(performance.now()-this.started));
    const allowed=new Set('turnId revision status from to date passengers tripIds factIds coverage operation topics changedFields activeLeg action pending reason repairCount mode scenario sampleRate segmentId state role text final name value message component count bytes chunks durationMs frames peak controlId utteranceId phase audioMs acousticCue cueStartMs stable confidence startMs endMs probability latencyMs ignored synthesisEnded playedSegments output queuedSamples remainingMs gapMs startDelayMs clientMs rms sentFrames lastFrameAgoMs muted note type untilMs engine ready elapsedMs measurementDelayMs basis seq source playedSamples startSample endSample inputEpoch full stablePrefix'.split(' '));
    if(event==='context.ready'){allowed.add('degraded');allowed.add('simple');}
    if(event==='jev.decision'||event==='listener.decision'){allowed.add('costUsd');allowed.add('suitability');}
    if(event==='tts.request'||event==='tts.retry'||event==='tts.headers'||event==='tts.first_pcm')allowed.add('attempt');
    if(event==='tts.pcm_loop')allowed.add('lagMs');
    if(event==='tts.delivery')for(const key of ['requestedTone','allowedTone','recipe','recipeVersion','fallbackReason'])allowed.add(key);
    if(event==='tts.mistral_controls')for(const key of ['requestedPace','appliedPace','fallbackReason'])allowed.add(key);
    if(event==='llm.delivery')allowed.add('pace');
    if(event==='llm.input')for(const key of ['textLength','textSha256'])allowed.add(key);
    if(event==='llm.context'||event==='jev.context')allowed.add('estimatedTokens');
    if(event.startsWith('address.')||event==='voice.speakers')for(const key of ['decision','requests','speakerId','speakers','complete','overlap'])allowed.add(key);
    if(event==='speaker_state'||event==='speaker_turn')for(const key of ['speakerId','primarySpeaker','enrolling','decision'])allowed.add(key);
    if(event==='transcript'){allowed.add('speaker');allowed.add('answerModel');}
    if(event==='llm.request'||event==='llm.failure'||event==='llm.retry'||event==='llm.headers'||event==='llm.provider'||event==='llm.first_delta'||event==='llm.first_content')allowed.add('attempt');
    if(event==='draft.promote')allowed.add('leadMs');
    if(event==='llm.retry')allowed.add('delayMs');
    if(event==='llm.failure'||event==='llm.retry')for(const key of ['limitSource','provider','retryAfterMs'])allowed.add(key);
    if(event==='llm.provider')allowed.add('provider');
    if(event==='jev.timing'){allowed.add('route');allowed.add('load');}
    if(event==='voice.version')allowed.add('version');
    if(event==='tts.budget')for(const key of ['running','queued'])allowed.add(key);
    if(event==='voice.input_rejected'){allowed.add('bufferedBytes');allowed.add('version');}
    const isAnswerEvent=source==='server'&&answerEvents.has(event);
    const fields=isAnswerEvent?answerFields:allowed;
    // Product mode records bounded numeric/boolean measurements only: even a
    // nominally harmless string field can carry user or provider content.
    const safe=Object.fromEntries(Object.entries(detail).filter(([key,value])=>fields.has(key)&&(!this.redactContent||typeof value!=='string')&&['string','number','boolean'].includes(typeof value)).map(([key,value])=>[key,typeof value==='string'?value.slice(0,2000):value]));
    const entry={sequence:++this.sequence,atMs:Math.round(performance.now()-this.started),source,event,detail:safe};
    this.events.push(entry);
    if(this.events.length>this.limit){this.events.shift();this.dropped++;}
    if(isAnswerEvent){this.answers.push(entry);if(this.answers.length>512)this.answers.shift();}
  }
  microphone(buffer:Buffer) {
    let peak=0;for(let i=0;i+1<buffer.length;i+=2)peak=Math.max(peak,Math.abs(buffer.readInt16LE(i))/32768);
    this.input.frames++;this.input.bytes+=buffer.length;this.input.peak=Math.max(this.input.peak,peak);
    this.input.lastAtMs=Math.round(performance.now()-this.started);
    if(this.input.lastAtMs-this.lastInputLog>=1000){
      this.record('server','microphone.received',{frames:this.input.frames,bytes:this.input.bytes,peak:Math.round(peak*10000)/10000});
      this.lastInputLog=this.input.lastAtMs;
    }
  }
  server(event:any) {
    if(event.type==='audio'){
      const key=`${event.turnId}:${event.segmentId}`;
      const info=this.audio.get(key)||{bytes:0,chunks:0,sampleRate:event.sampleRate};
      if(!info.chunks)this.record('server','audio.first_chunk',{turnId:event.turnId,segmentId:event.segmentId,sampleRate:event.sampleRate});
      info.bytes+=Buffer.byteLength(event.pcm,'base64');info.chunks++;this.audio.set(key,info);return;
    }
    if(event.type==='segment_end'){
      const key=`${event.turnId}:${event.segmentId}`;const info=this.audio.get(key);
      if(info){this.record('server','audio.segment_sent',{turnId:event.turnId,segmentId:event.segmentId,...info,durationMs:Math.round(info.bytes/2/info.sampleRate*1000)});this.audio.delete(key);}
    }
    if(event.type==='interrupt')this.audio.clear();
    const detail:TraceDetail={};
    for(const key of ['action','controlId','status','turnId','segmentId','state','role','text','final','name','value','message','component','reason','speaker','speakerId','primarySpeaker','enrolling','decision','utteranceId','inputEpoch','answerModel']){
      const value=event[key];if(['string','number','boolean'].includes(typeof value))detail[key]=typeof value==='string'?value.slice(0,4000):value;
    }
    if(event.type==='sources')detail.count=event.items.length;
    this.record('server',String(event.type),detail);
  }
  snapshot(){return structuredClone({id:this.id,startedAt:this.startedAt,elapsedMs:Math.round(performance.now()-this.started),models:this.models,input:this.input,dropped:this.dropped,answerEvents:this.answers,events:this.events,turnsV1:this.turns.snapshot()});}
}
