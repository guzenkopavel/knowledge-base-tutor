import {cloudProviderName} from './providers/cloud-chat-error.ts';
import type {TraceDetail} from './diagnostics.ts';
const talkerReasons=new Set(['glm_only','conversational','check_in','acknowledgement','serious_context','missing_context',
  'outside_talker_scope','long_input','product_context','not_streaming','speaker_routing','acoustic_cue','incompatible_config','joined_input']);

const stages = new Set(['llm.start','llm.request','llm.failure','llm.headers','llm.provider','llm.first_delta','llm.first_content','llm.first_group','llm.done','tts.start','tts.budget','tts.request','tts.prepared',
  'tts.headers','tts.first_event','tts.first_pcm','tts.blocked','tts.failure','audio.first_chunk','answer.model',
  'jev.decision','jev.fallback','jev.skip','jev.clip','turn.interrupt','playback.stall','dialogue.complete','dialogue.failure']);
const ms=(n:unknown):n is number=>typeof n==='number'&&Number.isSafeInteger(n)&&n>=0&&n<=3600000;
function attempt(epoch:number,id:number,at:number){
  return {epoch,utteranceId:id,turnId:null as number|null,outcome:'pending',reason:'unknown',route:'unknown',
    stage:'input',at:{input:at} as Record<string,number>,requests:0,synthesis:0,queueMs:0,blockedMs:0,
    llmAttempts:[] as {attempt:number;request:number;headers?:number;status?:number;provider?:string;firstDelta?:number;firstContent?:number}[],
    timingMode:'off',load:0,preconnect:'unknown',
    jevConfidence:null as number|null,jevSuitability:null as number|null,
    contextMs:null as number|null,contextRoute:'none',talkerRoute:'none',talkerReason:'unknown',
    maxReadGapMs:0,maxIntraSegmentGapMs:0,
    pcmToSendMs:null as number|null,waitSpeechMs:0,waitClipMs:0,pauses:0,resumes:0,
    firstAudioMs:null as number|null,contentMs:null as number|null,gapMs:null as number|null,
    behindClipMs:null as number|null,basis:'unknown',uncertaintyMs:null as number|null,missing:'no_submit',
    clips:[] as {id:string,ms:number}[],choice:null as string|null,selection:null as string|null,source:'unknown',clipPlayed:false,decision:'unknown',timing:'off',forecastMs:null as number|null,submissionRoute:'unknown',review:'off',reviewMs:null as number|null};
}
type Attempt=ReturnType<typeof attempt>;

/** Projection independent of the verbose event ring. Never copy free text or arbitrary keys. */
export class TurnSummary{
  private rows:Attempt[]=[];
  private epoch=0;
  private dropped=0;
  private current?:Attempt;
  private issued=new Set<number>();
  private started=new Set<number>();
  private clipEnd?:number;
  private lastId=-1;
  record(origin:'server'|'browser',event:string,d:TraceDetail,at:number){
    // Listener clips precede submission. Correlate by utterance, never by the
    // previous assistant turn. A sent clip alone is not evidence of playback.
    if((origin==='server'&&event==='listener.clip')||(origin==='browser'&&event==='listener.started')){
      if(!ms(d.utteranceId))return;
      const row=[...this.rows].reverse().find(x=>x.epoch===this.epoch&&x.utteranceId===d.utteranceId);
      if(!row)return;
      if(event==='listener.clip')row.at.listenerSent??=at;
      else if(row.at.listenerSent!==undefined)row.at.listenerStarted??=at;
      return;
    }
    if(origin==='browser'){this.browser(event,d,at);return;}
    if(event==='dialogue.reset'){
      this.epoch++;
      for(const row of this.rows)if(row.outcome==='pending')row.outcome='reset';
      this.lastId=-1;return;
    }
    const uid=d.utteranceId;
    if(ms(uid)&&['voice.vad','voice.review','voice.transcript','voice.endpoint','voice.empty_turn','dialogue.submit','dialogue.prefix','address.decision','policy.yield'].includes(event)){
      if(uid<this.lastId&&event!=='dialogue.submit')return;
      let r=event==='dialogue.submit'?[...this.rows].reverse().find(x=>x.epoch===this.epoch&&x.utteranceId===uid):this.rows.at(-1);
      if(uid<this.lastId&&r?.stage!=='prefix')return;
      if(!r||uid!==r.utteranceId||r.epoch!==this.epoch){
        if(r?.outcome==='pending'&&r.stage!=='prefix')r.outcome='superseded';
        r=attempt(this.epoch,uid,at);this.rows.push(r);this.lastId=uid;
        this.trim();
      }
      if(r.outcome!=='pending')return;
      if(event==='voice.vad'&&d.phase==='stop')r.at.stop=at;
      if(event==='voice.transcript'&&d.stable)r.at.stable=at;
      if(event==='voice.review'&&typeof d.status==='string'&&['ordinary','excluded','pending','error','incomplete','shadow','accepted','superseded'].includes(d.status)){
        r.review=d.status;if(ms(d.durationMs))r.reviewMs=d.durationMs;
      }
      if(event==='voice.endpoint'){
        r.at.endpoint=at;r.stage='endpoint';
        if(d.reason==='watchdog'||d.reason==='smart_turn')r.reason=d.reason;
      }
      if(event==='voice.empty_turn')r.outcome='empty';
      if(event==='address.decision'){
        r.at.address=at;
        if(d.decision!=='assistant')r.outcome='background';
      }
      if(event==='policy.yield')r.outcome='yielded';
      if(event==='dialogue.prefix')r.stage='prefix';
      if(event==='dialogue.submit'&&ms(d.turnId)){
        for(const prev of this.rows)if(prev!==r&&prev.epoch===r.epoch&&prev.utteranceId<r.utteranceId&&prev.stage==='prefix'&&prev.outcome==='pending'){
          prev.outcome='joined';prev.turnId=d.turnId;
        }
        r.turnId=d.turnId;r.at.submit=at;r.outcome='submitted';r.stage='submit';r.missing='no_playback';
        this.current=r;this.issued.clear();this.started.clear();this.clipEnd=undefined;
      }
      this.trim();return;
    }
    const r=this.current;
    if(!r||r.turnId!==d.turnId||r.outcome!=='submitted')return;
    if(event==='context.ready'){
      if(ms(d.durationMs))r.contextMs=d.durationMs;
      r.contextRoute=d.degraded===true?'degraded':d.simple===true?'simple':
        d.route==='current'||d.route==='quote'?d.route:'context';
      return;
    }
    if(event==='talker.route'&&(d.status==='parallel'||d.status==='reasoner')){
      r.talkerRoute=d.status;
      if(typeof d.reason==='string'&&talkerReasons.has(d.reason))r.talkerReason=d.reason;
    }
    if(event==='tts.read_gap'&&ms(d.durationMs))r.maxReadGapMs=Math.max(r.maxReadGapMs,d.durationMs);
    if(event==='policy.pause'||event==='policy.resume'||event==='policy.cancel'){
      r.at[event]??=at;
      if(event==='policy.pause')r.pauses++;
      if(event==='policy.resume')r.resumes++;
      return;
    }
    if(event==='output.wait_speech'&&ms(d.durationMs))r.waitSpeechMs+=d.durationMs;
    if(event==='output.wait_clip'&&ms(d.durationMs))r.waitClipMs+=d.durationMs;
    if(event==='tts.first_pcm'&&d.segmentId===-1)return;
    if(event==='tts.retry'&&d.segmentId===0&&d.attempt===2){r.at['tts.retry']??=at;return;}
    if(event==='jev.timing'&&['uncalibrated','alternate','ready'].includes(String(d.status))){
      if(d.mode==='active'||d.mode==='shadow')r.timingMode=d.mode;
      if(ms(d.load)&&d.load<=8)r.load=d.load;
      r.timing=String(d.status);if(ms(d.durationMs)&&d.durationMs)r.forecastMs=d.durationMs;
      if(d.route==='parallel'||d.route==='reasoner')r.submissionRoute=d.route;
    }
    if(event==='tts.preconnect'&&['used','cancelled','expired','failed'].includes(String(d.status))){
      r.preconnect=String(d.status);r.at[event]=at;
    }
    if(event==='talker.race'&&d.status==='talker')r.at.talkerReply=at;
    if(event==='jev.candidate'&&r.clips.length<8&&typeof d.action==='string'&&/^[a-z0-9._-]{1,64}$/i.test(d.action)&&ms(d.durationMs))
      r.clips.push({id:d.action,ms:d.durationMs});
    if(!stages.has(event))return;
    if(event==='audio.first_chunk'){
      const id=d.segmentId;
      if(typeof id!=='number'||!Number.isInteger(id)||id< -1||id>4096)return;
      if(this.issued.size<64)this.issued.add(id);
      if(id===-1){r.at.clipSent??=at;return;}
      if(r.at['audio.first_chunk']===undefined&&r.at['tts.first_pcm']!==undefined)
        r.pcmToSendMs=Math.max(0,at-r.at['tts.first_pcm']);
    }
    r.at[event]??=at;r.stage=event;
    if(event==='tts.first_pcm'&&this.clipEnd!==undefined)
      r.behindClipMs=Math.max(0,this.clipEnd-r.at[event]);
    if(event==='llm.request'){
      r.requests++;
      if(ms(d.attempt)&&r.llmAttempts.length<2)r.llmAttempts.push({attempt:d.attempt,request:at});
    }
    const current=r.llmAttempts.at(-1);
    if(current&&d.attempt===current.attempt){
      if(event==='llm.headers'&&ms(d.status)&&d.status>=100&&d.status<=599){
        current.headers=at;current.status=d.status;
      }
      if(event==='llm.provider'||event==='llm.failure'&&!current.provider)current.provider=cloudProviderName(d.provider);
      if(event==='llm.first_delta')current.firstDelta??=at;
      if(event==='llm.first_content')current.firstContent??=at;
    }
    if(event==='tts.request')r.synthesis++;
    if(event==='tts.budget'&&ms(d.durationMs))r.queueMs+=d.durationMs;
    if(event==='tts.blocked'&&ms(d.durationMs))r.blockedMs+=d.durationMs;
    if(event==='answer.model')r.route=/glm/i.test(String(d.answerModel))?'glm':/ministral/i.test(String(d.answerModel))?'ministral':/qwen/i.test(String(d.answerModel))?'qwen':'other';
    if(event==='jev.decision'){
      r.choice=r.clips.find(c=>c.id===d.action)?.id??null;
      if(typeof d.confidence==='number'&&d.confidence>=0&&d.confidence<=1)r.jevConfidence=d.confidence;
      if(typeof d.suitability==='number'&&d.suitability>=0&&d.suitability<=1)r.jevSuitability=d.suitability;
    }
    if(event==='jev.decision'&&['quiet','eligible','deferred_ack','low_confidence'].includes(String(d.status)))r.decision=String(d.status);
    if(event==='jev.fallback'&&['local_wait','cancelled','timeout','unavailable'].includes(String(d.status)))r.decision=String(d.status);
    if(event==='jev.skip'&&['cooldown','time_gap','family_cooldown','clip_cooldown','frequency','occupied','inactive','no_match','empty_pack','main_has_opening','too_late','main_ready','cancelled'].includes(String(d.reason)))r.decision=String(d.reason);
    if(event==='jev.clip'){
      r.selection=r.clips.find(c=>c.id===d.action)?.id??null;
      if(['jev','glm','talker','local_wait'].includes(String(d.reason)))r.source=String(d.reason);
    }
    if(event==='tts.budget'&&d.phase==='rejected'&&['queue_full','queue_timeout','configuration_conflict','prefetch_exists'].includes(String(d.reason)))r.reason=String(d.reason);
    if(event==='tts.failure'&&!r.reason.startsWith('queue_')&&!r.reason.startsWith('http_')&&
      ['unsupported','invalid_audio','timeout','rate_limit','funding','canceled','unavailable'].includes(String(d.reason)))r.reason=String(d.reason);
    if(event==='tts.headers'&&ms(d.status)&&d.status>=400)r.reason='http_'+(d.status<=599?d.status:'other');
    if(event==='dialogue.failure'||event==='playback.stall'||event==='turn.interrupt'||event==='dialogue.complete'){
      r.outcome=event==='dialogue.complete'?'complete':event==='turn.interrupt'?'interrupted':'failed';
      if(event==='playback.stall')r.reason='player_timeout';
      if(event==='dialogue.failure'&&['quota','transport','invalid_audio','timeout','upstream','cancelled'].includes(String(d.reason)))r.reason=String(d.reason);
      this.trim();
    }
  }
  private browser(event:string,d:TraceDetail,at:number){
    const r=this.current,id=d.segmentId;
    if(r&&r.turnId===d.turnId&&event==='playback.paused'&&r.at['policy.pause']!==undefined){
      r.at[event]??=at;return;
    }
    if(!r||r.outcome!=='submitted'||r.turnId!==d.turnId||typeof id!=='number'||!this.issued.has(id))return;
    if(event==='playback.underrun'&&id>=0&&this.started.has(id)&&ms(d.gapMs)){
      r.maxIntraSegmentGapMs=Math.max(r.maxIntraSegmentGapMs,d.gapMs);
      return;
    }
    if(event==='playback.segment_played'&&this.started.has(id)){
      if(id===-1&&this.clipEnd===undefined){
        this.clipEnd=at;r.at.clipEnd=at;
        if(r.at['tts.first_pcm']!==undefined)r.behindClipMs=Math.max(0,at-r.at['tts.first_pcm']);
      }
      return;
    }
    if(event!=='playback.started'||this.started.has(id)||!ms(d.measurementDelayMs)||d.measurementDelayMs>5000)return;
    this.started.add(id);
    if(r.at.content!==undefined)return;
    if(id===-1){r.clipPlayed=true;r.at.clipStart=at;}else r.at.content=at;
    const since=d.sinceEndMs;
    if(!ms(since)||!ms(d.uncertaintyMs)||d.uncertaintyMs>1000||since< (r.firstAudioMs??0)){
      r.missing='no_capture_boundary';return;
    }
    r.basis='vad';r.uncertaintyMs=d.uncertaintyMs;
    if(id===-1||!r.clipPlayed)r.firstAudioMs=since;
    if(id>=0){
      r.contentMs=since;
      if(r.clipPlayed&&ms(d.clipGapMs)&&d.clipGapMs<=since)r.gapMs=d.clipGapMs;
      if(r.firstAudioMs!==null)r.missing='none';
    }
  }
  private trim(){
    const limit=this.rows.at(-1)?.outcome==='pending'||this.rows.at(-1)?.outcome==='submitted'?129:128;
    while(this.rows.length>limit){this.rows.shift();this.dropped++;}
  }
  snapshot(){return {dropped:this.dropped,turns:this.rows};}
}
