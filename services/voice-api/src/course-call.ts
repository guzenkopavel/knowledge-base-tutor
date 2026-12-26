import {measureOutput,voiceTrace} from './course-timing.ts';
import * as live from '@voice/voice-protocol/course-v2';
import {LiveOutput,stage} from './course-live.ts';
import type {LiveIngress} from './course-channel.ts';
import type {SpeakerGuard} from './course-speaker.ts';
import {randomUUID} from 'node:crypto';
import {WebSocket,WebSocketServer} from 'ws';
import {admission,courseControl,courseEvent,courseOutput,decision,speech,
  type CourseOutput,type CourseControl} from '@voice/voice-protocol/course-v1';
import {connectPipecat,type VoiceInput,type VoiceEvent} from './voice-input.ts';
import {courseLocal} from './providers/course-local.ts';
import {CourseBoundary} from './course-boundary.ts';
import {CourseTransportError,type Ingress} from './course-channel.ts';
import {TurnGate} from './turn.ts';
import {PlaybackWindow} from './playback-window.ts';
import {PlaybackTelemetry} from './playback-telemetry.ts';

import type {PilotCalls} from './providers/course-pilot.ts';
type Options={pilot?:PilotCalls;port:number;origin:string;ingress:Ingress;liveIngress?:LiveIngress;inputUrl:string;inputToken:string;
  liveSynth?:typeof courseLocal;connect?:typeof connectPipecat;synthesize?:typeof courseLocal;diarized?:boolean;speaker?:(live:boolean)=>SpeakerGuard};
type Turn={turnId:string;deliveryId:string;inputRev:number;text:string;confidence:number|null;echo:string;uncertain:boolean;checks:Promise<boolean>[]};
type Part={totalSamples:number;spanStart:number;spanEnd:number;last:boolean};
type Playback={id:string;deliveryId:string;contentRev:string;controller:AbortController;window:PlaybackWindow;
  parts:Part[];index:number;played:number;total:number;telemetry:PlaybackTelemetry};
type ErrorCode=Extract<CourseOutput,{type:'course.v1.error'}>['code'];

// Dedicated listener: the ordinary call, personal generation and capture are
// never instantiated, even when access to Courses is denied.
export function courseServer(o:Options){
  const server=new WebSocketServer({port:o.port,host:'127.0.0.1',maxPayload:16384,
    perMessageDeflate:false,verifyClient:({req}:{req:import("node:http").IncomingMessage})=>req.headers.origin===o.origin&&(req.url==='/course.v1'||(!!o.liveIngress&&req.url==='/course.v2'))});
  server.on('connection',(ws,req)=>new CourseCall(ws,o,req.url==='/course.v2'));
  return server;
}

class CourseCall {
  private readonly scope=new AbortController();
  private readonly boundary:CourseBoundary;
  private callId='';
  private lease?:ReturnType<typeof admission.parse>;
  private seq=0;
  private muted=false;
  private capturing=false;
  private confirming=false;
  private guard?:SpeakerGuard;
  private input?:VoiceInput;
  private queue=Promise.resolve();
  private pending=0;
  private turn?:Turn;
  private timer?:NodeJS.Timeout;
  private heartbeat?:NodeJS.Timeout;
  private opening:NodeJS.Timeout;
  private playback?:Playback;
  private spoken='';
  private echoUntil=0;
  private readonly outputs=new TurnGate();
  private stream?:ReturnType<PilotCalls['open']>;
  private output?:LiveOutput;
  private requests=new Set<string>();
  private vadAt=0;
  constructor(private ws:WebSocket,private o:Options,private v2=false){
    // v2 admission can require a fresh Library authorization.
    this.opening=setTimeout(()=>this.fail('authority'),v2?20000:6000);
    this.boundary=new CourseBoundary(!!o.diarized,v2);
    ws.on('close',()=>this.close());
    ws.on('error',()=>this.close());
    ws.on('message',(data,binary)=>{
      if(this.scope.signal.aborted)return;
      try{
        if(binary){
          if(!this.input||!(data instanceof Buffer)||data.length%2||data.length>4800||!data.length)
            return this.fail('protocol');
          if(!this.muted&&!this.confirming){this.guard?.capture(data);this.input.sendAudio(data);}
        }else if(this.v2)this.liveControl(live.courseControl.parse(JSON.parse(data.toString())));
        else this.control(courseControl.parse(JSON.parse(data.toString())));
      }catch{this.fail('protocol');}
    });
  }
  private liveSend(body:live.CourseOutput){
    if(this.ws.readyState===WebSocket.OPEN&&!this.scope.signal.aborted)this.ws.send(JSON.stringify(live.courseOutput.parse(body)));
  }
  private liveControl(c:live.CourseControl){
    if(c.type==='course.v2.open'||c.type==='course.v2.mute')
      return this.control(courseControl.parse({...c,type:c.type.replace('v2','v1')}));
    if(!this.lease||!this.input)return this.fail('authority');
    if(c.type==='course.v2.played')return this.output?.played(c);
    if(this.requests.size>=4096&&!this.requests.has(c.requestId))return this.fail('protocol');
    if(c.type==='course.v2.stop'){
      this.requests.add(c.requestId);
      if(this.output?.request.requestId===c.requestId)this.output.stop();
      return;
    }
    if(this.requests.has(c.requestId))return;
    this.requests.add(c.requestId);
    if(this.turn||this.confirming)return this.liveSend({type:'course.v2.error',code:'stale',requestId:c.requestId});
    this.output?.stop();
    const output:LiveOutput=new LiveOutput(c,this.outputs,{
      callId:this.callId,generation:this.lease.generation,scopeRev:this.lease.scopeRev,
      cloud:this.stream?.(),duplex:this.capturing,post:this.o.liveIngress!,send:e=>this.liveSend(e),synthesize:this.o.liveSynth??this.o.synthesize??courseLocal,
      echo:text=>{this.spoken=text;},
      finish:()=>{if(this.output===output){this.output=undefined;this.echoUntil=performance.now()+900;}}
    });
    this.output=output;
    void measureOutput(this.callId,c.requestId,()=>output.run()).catch(()=>this.fail('unavailable'));
  }
  private ingress(event:Parameters<Ingress>[0],signal:AbortSignal){
    if(!this.v2)return this.o.ingress(event,signal);
    return this.o.liveIngress!(live.courseEvent.parse({...event,type:event.type.replace('v1','v2')}),signal);
  }
  private send(body:CourseOutput){
    if(this.v2)return this.liveSend(live.courseOutput.parse({...body,type:body.type.replace('v1','v2')}));
    if(this.ws.readyState===WebSocket.OPEN&&!this.scope.signal.aborted)this.ws.send(JSON.stringify(courseOutput.parse(body)));
  }
  private fail(code:ErrorCode){
    if(this.playback)this.send({type:'course.v1.interrupted',playbackId:this.playback.id});
    this.send({type:'course.v1.error',code});
    this.close();
  }
  private close(){
    if(this.scope.signal.aborted)return;
    clearTimeout(this.opening);clearTimeout(this.timer);clearInterval(this.heartbeat);
    this.output?.stop();this.scope.abort();this.guard?.close();this.input?.close();this.stop(false);this.turn=undefined;this.spoken='';
    this.ws.close();
    this.releaseCall();
  }
  private releaseCall(){
    if(this.lease){
      const event=courseEvent.parse(this.envelope('closed'));
      void this.ingress(event,AbortSignal.timeout(2000)).catch(()=>{});
    }
  }
  private envelope(kind:string,turn?:Turn){
    return {type:'course.v1.'+kind,callId:this.callId,turnId:turn?.turnId??this.callId,
      generation:this.lease!.generation,scopeRev:this.lease!.scopeRev,seq:++this.seq,
      deliveryId:turn?.deliveryId??this.lease!.deliveryId,inputRev:turn?.inputRev??0};
  }
  private post(kind:string,turn?:Turn,extras:Record<string,unknown>={}){
    const e=courseEvent.parse({...this.envelope(kind,turn),...extras});
    if(++this.pending>80)this.fail('unavailable');
    const reply=this.queue.then(()=>{
      this.scope.signal.throwIfAborted();
      return this.ingress(e,this.scope.signal);
    }).finally(()=>{this.pending--;});
    this.queue=reply.then(()=>{},error=>this.fail(error instanceof CourseTransportError?'unavailable':'authority'));
    return reply;
  }
  private async refresh(){
    const lease=admission.parse(await this.post('lease'));
    if(lease.generation!==this.lease!.generation||lease.scopeRev!==this.lease!.scopeRev)throw Error('Stale');
    this.lease=lease;
  }
  private async open(c:Extract<CourseControl,{type:'course.v1.open'}>){
    this.callId=c.callId;
    const mark=voiceTrace(c.callId);
    const admissionStart=performance.now();
    // Once sent, admission may commit even when the browser disconnects.
    // Allow its bounded reply to identify and close that exact lease.
    const lease=admission.parse(await this.ingress(c,AbortSignal.timeout(6000)));
    mark?.('admission',admissionStart);
    this.lease=lease;
    if(this.scope.signal.aborted)return this.releaseCall();
    if(this.v2)this.stream=this.o.pilot?.open(c.callId,()=>this.output?.stop(),this.scope.signal);
    this.guard=this.o.speaker?.(this.v2);
    clearTimeout(this.opening);
    this.opening=setTimeout(()=>this.fail('stt'),10000);
    // Every real command validates the same call lease. Do not accumulate
    // redundant heartbeats behind a slow command or a pending lease check.
    this.heartbeat=setInterval(()=>{
      if(!this.pending)void this.refresh().catch(()=>this.fail('authority'));
    },1000);
    const inputStart=performance.now();
    try{
      this.input=await (this.o.connect??connectPipecat)({callId:c.callId,sampleRate:24000,terms:[],
        signal:this.scope.signal,url:this.o.inputUrl,token:this.o.inputToken,diarization:this.o.diarized,
        onEvent:event=>{try{this.receive(event);}catch{this.fail('stt');}}});
    }catch{return this.fail('stt');}
    clearTimeout(this.opening);
    if(this.scope.signal.aborted){this.input.close();return;}
    mark?.('connectPipecat',inputStart);
    this.send({type:'course.v1.ready',callId:c.callId});
  }
  private control(c:CourseControl){
    if(c.type==='course.v1.open'&&!this.callId)return void this.open(c).catch(()=>this.fail('authority'));
    if(!this.lease||!this.input)return this.fail('authority');
    switch(c.type){
      case 'course.v1.mute':
        this.capturing=!c.muted;this.muted=c.muted;this.input?.mute(c.muted);
        if(c.muted)this.guard?.discard();
        if(c.muted&&this.turn)this.finish('unknown','uncertain');
        return;
      case 'course.v1.speak':return this.speak(c);
      case 'course.v1.played':return this.played(c);
      case 'course.v1.stop':return this.stop();
      default:this.fail('protocol');
    }
  }
  private receive(e:VoiceEvent){
    if(this.scope.signal.aborted)return;
    if(e.type==='error'){this.fail('stt');return;}
    if(this.muted||this.confirming||!this.lease)return;
    if(e.type==='vad'&&e.phase==='stop')this.guard?.edge?.();
    if(e.type==='vad'&&e.phase==='start'){
      clearTimeout(this.timer);
      this.guard?.start();
      this.vadAt=performance.now();
      const echo=this.output||this.playback||performance.now()<this.echoUntil?this.spoken:'';
      this.output?.stop();
      this.stop();
      stage('vad_to_cancel',this.vadAt);
      if(this.turn)return;
      const t=this.turn={turnId:randomUUID(),deliveryId:this.lease.deliveryId,inputRev:0,text:'',confidence:null,echo,uncertain:false,checks:[]};
      this.send({type:'course.v1.start',turnId:t.turnId});
      void this.post('start',t).then(body=>{
        if(decision.parse(body).status!=='accepted'&&this.turn===t){
          this.turn=undefined;this.send({type:'course.v1.error',code:'stale'});
        }
      }).catch(()=>this.fail('authority'));
      return;
    }
    const t=this.turn;
    if(!t)return;
    if(e.type==='transcript'&&e.text){
      t.confidence=e.confidence;
      // Do not present unverified third-party text. Only the final may be committed.
      if(t.echo||this.o.diarized||this.guard)return;
      const text=(t.text+' '+e.text).trim();
      const inputRev=++t.inputRev;
      void this.post('partial',t,{text}).then(body=>{
        if(this.turn===t&&decision.parse(body).status==='accepted')this.send({type:'course.v1.partial',turnId:t.turnId,inputRev,text});
      }).catch(()=>this.fail('unavailable'));
    }
    if(e.type==='empty_turn'){
      if(process.env.COURSE_VOICE_TIMINGS==='1')console.info('course input empty_turn');
      return this.finish('unknown','uncertain');
    }
    if(e.type!=='endpoint')return;
    stage('vad_to_endpoint',this.vadAt);
    clearTimeout(this.timer);
    const result=this.boundary.classify(e,t.echo,t.confidence);
    if(result.author!=='verified')return this.finish(result.author,'uncertain');
    if(this.guard)t.checks.push(this.guard.check());
    t.text=(t.text+' '+e.text).trim();
    if(t.text.length>4096)return this.finish('unknown','uncertain');
    t.uncertain ||= result.end==='uncertain';
    this.timer=setTimeout(()=>this.finish('verified',t.uncertain?'uncertain':'complete'),result.waitMs);
  }
  private finish(author:'verified'|'echo'|'unknown',end:'complete'|'uncertain'){
    clearTimeout(this.timer);
    const t=this.turn;if(!t)return;
    this.turn=undefined;
    if(author!=='verified')this.guard?.discard();
    // Keep the pending turn visible until its decision arrives. Otherwise a new
    // VAD start can hide an older accepted answer during a slow callback.
    this.confirming=true;
    void this.confirm(t,author,end).catch(()=>this.fail('unavailable')).finally(()=>{this.confirming=false;});
  }
  private async confirm(t:Turn,author:'verified'|'echo'|'unknown',end:'complete'|'uncertain'){
    const checkAt=performance.now();
    // Text dissimilarity only excludes an obvious echo. It cannot establish
    // that the authorized learner spoke. Live input requires speaker evidence.
    if(this.v2&&!this.guard&&author==='verified')author='unknown';
    if(this.guard&&author==='verified'&&(!t.checks.length||!(await Promise.all(t.checks)).every(Boolean)))author='unknown';
    if(this.scope.signal.aborted)return;
    stage('speaker_wait',checkAt);
    if(process.env.COURSE_VOICE_TIMINGS==='1')console.info('course input',author,end);
    const text=author==='verified'?t.text:'';
    const inputRev=++t.inputRev;
    await this.post('final',t,{text,author,end}).then(body=>{
      const result=decision.parse(body);
      this.send({type:'course.v1.final',turnId:t.turnId,inputRev,text,decision:result});
    }).catch(()=>this.fail('unavailable'));
  }
  private stop(report=true){
    const p=this.playback;if(!p)return;
    this.playback=undefined;p.controller.abort();p.window.close();p.telemetry.clear();
    this.echoUntil=performance.now()+900;
    if(report){
      this.send({type:'course.v1.interrupted',playbackId:p.id});
      void this.post('interrupted',undefined,{deliveryId:p.deliveryId,playbackId:p.id}).catch(()=>this.fail('authority'));
    }
  }
  private speak(c:Extract<CourseControl,{type:'course.v1.speak'}>){
    this.stop();
    const controller=new AbortController(),id=randomUUID(),telemetry=new PlaybackTelemetry(24000);
    let at=0,to=0,remaining=0,last=false;
    const window=new PlaybackWindow(controller.signal,chunk=>{
      const segment=p.parts.length,totalSamples=Buffer.byteLength(chunk.pcm,'base64')/2;
      remaining-=totalSamples;
      p.parts.push({totalSamples,spanStart:at,spanEnd:remaining?at:to,last:!remaining&&last});
      telemetry.issue({type:'audio',turnId:1,...chunk,segmentId:segment,text:''});
      this.send({type:'course.v1.audio',playbackId:id,deliveryId:c.deliveryId,segment,pcm:chunk.pcm,sampleRate:24000});
    },()=>this.stop());
    const p:Playback=this.playback={controller,window,id,telemetry,index:0,total:0,played:0,parts:[],deliveryId:c.deliveryId,contentRev:''};
    const run=async()=>{
      const message=speech.parse(await this.post('speak',undefined,{deliveryId:c.deliveryId}));
      p.contentRev=message.contentRev;
      const authorizePacket=message.protected?async()=>{
        controller.signal.throwIfAborted();
        const next=speech.parse(await this.post('speak',undefined,{deliveryId:c.deliveryId}));
        controller.signal.throwIfAborted();
        if(!next.protected||next.contentRev!==p.contentRev||next.text!==message.text)throw Error('Stale delivery');
      }:undefined;
      const sentences=[...new Intl.Segmenter('en',{granularity:'sentence'}).segment(message.text)];
      let index=0;
      for(const {segment} of sentences){
        controller.signal.throwIfAborted();
        if(index&&authorizePacket)await authorizePacket();
        const pcm=await (this.o.synthesize??courseLocal)(segment,c.voice??'auto',controller.signal);
        if(!authorizePacket)await this.refresh();
        controller.signal.throwIfAborted();
        this.spoken=message.text;
        remaining=pcm.length/2;to=at+[...segment].length;last=++index===sentences.length;
        // One public receipt per second or sentence rather than ten serialized
        // database round trips. Protected speech retains the 100 ms grant fence.
        await window.write({pcm:pcm.toString('base64'),sampleRate:24000,segmentId:index,text:''},
          undefined,authorizePacket,authorizePacket?100:1000);
        at=to;
      }
      window.finish();
      this.send({type:'course.v1.audioEnd',playbackId:id});
    };
    void run().catch(()=>{if(this.playback===p){this.spoken='';this.stop();this.send({type:'course.v1.error',code:'tts'});}});
  }
  private played(c:Extract<CourseControl,{type:'course.v1.played'}>){
    const p=this.playback;
    if(!p||p.id!==c.playbackId||c.segment!==p.index||c.playedSamples<=p.played)return;
    const part=p.parts[c.segment];if(!part||c.playedSamples>part.totalSamples)return;
    if(!p.telemetry.cursor({type:'playback_cursor',source:{kind:'reply',turnId:1,segmentId:c.segment},
      seq:this.seq+1,playedSamples:c.playedSamples,sampleRate:24000,reason:'progress'}))return;
    const done=c.playedSamples===part.totalSamples;
    p.total+=c.playedSamples-p.played;p.played=done?0:c.playedSamples;
    if(done)p.index++;
    p.window.progress(p.total/24);
    const complete=part.last&&done;
    void this.post('playback',undefined,{deliveryId:p.deliveryId,playbackId:p.id,contentRev:p.contentRev,
      segment:c.segment,playedSamples:c.playedSamples,totalSamples:part.totalSamples,sampleRate:24000,
      spanStart:part.spanStart,spanEnd:done?part.spanEnd:part.spanStart,complete}).catch(()=>this.fail('authority'));
    if(complete)this.stop(false);
  }
}
