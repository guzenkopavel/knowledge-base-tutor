import { clientEventSchema, serverEventSchema, type MemoryEditAction, type ServerEvent } from '@voice/voice-protocol';
import { CallAudio, type CallAudioCallbacks } from './audio';
import type { DiagnosticDetail, DiagnosticName } from '@voice/voice-protocol/diagnostics';

export type CallSessionCallbacks = {
  onReplyPcm?: CallAudioCallbacks['onReplyPcm'];
  onEvent?: (event: ServerEvent) => void;
  onMicrophoneFrame?: (pcm: Int16Array) => void;
  onLocalSpeech?: () => void;
  onConnectionClosed?: (event: CloseEvent) => void;
};

export class CallSession {
  private websocket?: WebSocket;
  private audio?: CallAudio;
  private closed = false;
  private muted = false;
  private inputReady=false;
  private dialogueTiming=false;
  private anchors:{sample:number;at:number;error:number}[]=[];
  private edge?:{turnId:number;at:number;error:number};
  private clipEnd?:number;
  private capture(sample:number,count:number){
    const at=performance.now(),last=this.anchors.at(-1),duration=count/24;
    if(last&&(last.sample!==sample||Math.abs(at-last.at-duration)>100))this.anchors=[];
    this.anchors.push({sample:sample+count,at,error:Math.ceil(duration+Math.abs(at-(last?.at??at)-duration))});
    if(this.anchors.length>750)this.anchors.shift();
  }
  private mode: 'voice' | 'text' = 'voice';
  private callId?:string;
  private started=performance.now();
  private submitted=new Map<number,number>();private audioStarts=new Set<string>();
  private pendingDiagnostics:{name:DiagnosticName;detail:DiagnosticDetail}[]=[];
  private microphoneTimer?:ReturnType<typeof setInterval>;
  private microphoneStats={frames:0,samples:0,energy:0,peak:0,sentFrames:0,lastFrameAt:0};
  private telemetry=false;private cursorSeq=0;private referenceSeq=0;

  constructor(private readonly callbacks: CallSessionCallbacks = {}) {}

  get active() { return Boolean(this.websocket && !this.closed); }
  get sampleRate() { return this.audio?.sampleRate ?? 0; }
  get journalUrl(){return this.callId?`/api/diagnostics/${this.callId}`:undefined;}
  shown(turnId:number,deliveryId:string){if(this.active)this.send({type:'shown',turnId,deliveryId});}
  markProblem(){this.diagnostic('marker',{note:'Пользователь отметил сбой'});}
  private diagnostic(name:DiagnosticName,detail:DiagnosticDetail){
    if(this.closed)return;
    const item={name,detail:{...detail,clientMs:Math.round(performance.now()-this.started)}};
    if(this.websocket?.readyState===WebSocket.OPEN)this.send({type:'diagnostic',...item});
    else {this.pendingDiagnostics.push(item);if(this.pendingDiagnostics.length>20)this.pendingDiagnostics.shift();}
  }
  private reportMicrophone(){
    const s=this.microphoneStats;
    this.diagnostic('microphone.summary',{frames:s.frames,sentFrames:s.sentFrames,rms:Math.round(Math.sqrt(s.energy/(s.samples||1))*10000)/10000,peak:Math.round(s.peak*10000)/10000,lastFrameAgoMs:s.lastFrameAt?Math.round(performance.now()-s.lastFrameAt):-1,muted:this.muted});
    this.microphoneStats={frames:0,samples:0,energy:0,peak:0,sentFrames:0,lastFrameAt:s.lastFrameAt};
  }

  async start(mode: 'voice' | 'text' = 'voice', instructions?: string, personaId?: string, listenerFeedback=false, speakerRouting=false, protectedMode=false) {
    if (this.websocket) throw new Error('Call is already active');
    this.inputReady=false;this.dialogueTiming=false;this.anchors=[];this.edge=undefined;this.clipEnd=undefined;
    this.mode = mode;
    if(protectedMode){
      const response=await fetch('/api/personas',{cache:'no-store',signal:AbortSignal.timeout(1000)});
      if(!response.ok||(await response.json()).protectedModeV1!==1)throw new Error('Защищённое подключение недоступно.');
    }
    try{
      const response=await fetch('/api/health?capabilities=1',{signal:AbortSignal.timeout(1000)});
      const health=await response.json();this.telemetry=health.capabilities?.playbackTelemetryV1===true;
    }catch{this.telemetry=false;}
    if(this.closed)return;
    if (mode === 'voice') this.audio = new CallAudio({
      onReplyPcm:this.callbacks.onReplyPcm,
      onCursor:cursor=>{if(this.telemetry)this.send({type:'playback_cursor',seq:++this.cursorSeq,...cursor});},
      onReference:(pcm,startSample)=>{if(this.inputReady&&this.telemetry)this.send({type:'playback_reference',seq:++this.referenceSeq,startSample,pcm:this.encode(pcm)});},
      onPlaybackProgress: (turnId,playedMs) => this.send({type:'playback_progress',turnId,playedMs}),
      onPlaybackError:message=>{this.callbacks.onEvent?.({type:'error',message});void this.end();},
      onTrace:(name,detail)=>{
        const edge=this.edge;
        if(name==='playback.started'&&edge&&edge.turnId===detail.turnId){
          const at=performance.now()-Number(detail.measurementDelayMs);
          const sinceEndMs=Math.round(at-edge.at);
          const clipGapMs=this.clipEnd===undefined?undefined:Math.max(0,Math.round(at-this.clipEnd));
          this.diagnostic(name,{...detail,sinceEndMs,uncertaintyMs:edge.error,...(clipGapMs===undefined?{}:{clipGapMs})});
        }else this.diagnostic(name,detail);
        if(name==='playback.started'){
          const turnId=Number(detail.turnId),start=this.submitted.get(turnId);
          if(start!==undefined){
            for(const metric of ['first_audio',...(Number(detail.segmentId)>=0?['first_content_audio']:[])]){
              const key=turnId+':'+metric;if(this.audioStarts.has(key))continue;this.audioStarts.add(key);
              this.diagnostic(('latency.'+metric) as DiagnosticName,{turnId,value:Math.round(performance.now()-start),measurementDelayMs:detail.measurementDelayMs,basis:'browser_received_submit_to_playback'});
            }
          }
        }
      },
      onMicrophoneFrame: (pcm,startSample) => {
        const s=this.microphoneStats;s.frames++;s.samples+=pcm.length;s.lastFrameAt=performance.now();
        for(const value of pcm){const level=value/32768;s.energy+=level*level;s.peak=Math.max(s.peak,Math.abs(level));}
        this.callbacks.onMicrophoneFrame?.(pcm);
        this.sendAudio(pcm,startSample);
      },
      // Volume alone also detects noise and speaker echo. The server confirms
      // recognized words before sending an interrupt that stops playback.
      onSegmentPlayed: segment => {
        if(segment.turnId===this.edge?.turnId&&segment.segmentId===-1)this.clipEnd=performance.now();
        this.diagnostic('playback.segment_played',{turnId:segment.turnId,segmentId:segment.segmentId});this.send({
        type: 'played', turnId: segment.turnId, segmentId: segment.segmentId, text: segment.text,
      });},
      onPlaybackDone: turnId => {const start=this.submitted.get(turnId);if(start!==undefined)this.diagnostic('latency.content_end',{turnId,value:Math.round(performance.now()-start)});this.diagnostic('playback.done',{turnId});this.send({ type: 'playback_done', turnId });},
    });
    try { await this.audio?.start(); } catch (error) { this.cleanup(); throw error; }
    if (this.closed) { this.cleanup(); return; }
    this.websocket = new WebSocket(`${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}/ws`);
    this.websocket.binaryType = 'arraybuffer';
    this.websocket.onopen = () => {
      this.send({ type: 'start', mode, instructions, personaId, sampleRate: this.audio?.sampleRate ?? 48000, ...(protectedMode?{protectedModeV1:1 as const}:{}), ...(mode==='voice'?{playbackFlowControl:true,...(this.telemetry?{playbackTelemetry:1}:{}),...(speakerRouting?{speakerRouting:1}:{}),...(listenerFeedback && {listenerFeedback:true})}:{}) }); this.send({type:'mute',muted:this.muted});
      for(const item of this.pendingDiagnostics)this.send({type:'diagnostic',...item});this.pendingDiagnostics=[];
      if(mode==='voice')this.microphoneTimer=setInterval(()=>this.reportMicrophone(),1000);
    };
    this.websocket.onmessage = event => this.receive(event.data);
    this.websocket.onclose = event => {
      if (this.closed) return;
      this.closed = true;
      this.cleanup();
      this.callbacks.onConnectionClosed?.(event);
    };
    this.websocket.onerror = () => undefined;
  }

  sendText(text: string) { this.send({ type: 'text', text }); }
  editMemory(callId:string,turnId:number,action:MemoryEditAction){
    this.send({type:'memory_edit',callId,turnId,action});
  }
  enrollSpeaker(){this.send({type:'enroll_speaker'});}
  interrupt() {
    this.audio?.interrupt();
    this.send({ type: 'interrupt' });
  }
  setMuted(muted: boolean) { this.anchors=[];this.edge=undefined;this.muted=muted; this.audio?.setMuted(muted); this.send({ type: 'mute', muted }); }

  async end() {
    if (this.closed) return;
    if(this.mode==='voice')this.reportMicrophone();
    this.send({ type: 'end' });
    this.closed = true;
    this.cleanup();
  }

  private receive(raw: unknown) {
    if (typeof raw !== 'string') return;
    try {
      const event = serverEventSchema.parse(JSON.parse(raw));
      if(event.type==='state'&&(event.inputReady||(!this.dialogueTiming&&['speaking','listening'].includes(event.state))))this.inputReady=true;
      if(event.type==='call_info'){this.callId=event.callId;this.dialogueTiming=event.dialogueTiming===1;}
      if(event.type==='transcript'&&event.role==='user'&&event.final){
        this.edge=undefined;this.clipEnd=undefined;
        const end=event.inputBoundary?.endSample;
        if(end!==undefined&&event.turnId!==undefined){
          const match=this.anchors.find(x=>x.sample>=end);
          if(match&&match.sample-end<=match.error*24)this.edge={at:match.at-(match.sample-end)/24,error:match.error,turnId:event.turnId};
        }
      }
      if(event.type==='transcript'&&event.role==='user'&&event.final&&event.turnId!==undefined){this.submitted.clear();this.audioStarts.clear();this.submitted.set(event.turnId,performance.now());}
      if(event.type==='listener_audio'){
        if(this.audio?.playListener(event.pcm,event.sampleRate,event.utteranceId))this.send({type:'listener_started',utteranceId:event.utteranceId});
        return;
      }
      if (event.type === 'audio' && !this.audio?.play(event))this.diagnostic('audio.rejected',{turnId:event.turnId,segmentId:event.segmentId});
      if (event.type === 'interrupt') { this.audio?.interrupt(); this.audio?.startTurn(event.turnId); }
      if(event.type==='playback_control'){const queuedSamples=this.audio?.[event.action](event.turnId,event.controlId)??0;this.send({type:'playback_control_ack',turnId:event.turnId,controlId:event.controlId,action:event.action,queuedSamples});}
      if (event.type === 'segment_end') this.audio?.endSegment(event.turnId, event.segmentId, event.text);
      if (event.type === 'audio_end') this.audio?.endTurn(event.turnId);
      if (event.type === 'ended') {
        this.closed = true;
        this.cleanup();
      }
      this.callbacks.onEvent?.(event);
    } catch {
      this.callbacks.onEvent?.({ type: 'error', message: 'Неверный формат события сервера.' });
    }
  }

  private encode(pcm:Int16Array){return btoa(String.fromCharCode(...new Uint8Array(pcm.buffer,pcm.byteOffset,pcm.byteLength)));}
  private sendAudio(pcm: Int16Array,startSample?:number) {
    if (!this.websocket || this.websocket.readyState !== WebSocket.OPEN) return;
    if(!this.inputReady)return;
    if(this.dialogueTiming&&this.telemetry&&!this.muted&&startSample!==undefined)this.capture(startSample,pcm.length);
    if(this.telemetry&&startSample!==undefined)this.send({type:'input_audio',startSample,pcm:this.encode(this.muted?new Int16Array(pcm.length):pcm)});
    else this.websocket.send(this.muted ? new Uint8Array(pcm.byteLength) : new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength));
    this.microphoneStats.sentFrames++;
  }

  private send(value: unknown) {
    if (!this.websocket || this.websocket.readyState !== WebSocket.OPEN) return;
    const event = clientEventSchema.parse(value);
    this.websocket.send(JSON.stringify(event));
  }

  private cleanup() {
    clearInterval(this.microphoneTimer);
    this.websocket?.close();
    this.websocket = undefined;
    this.audio?.close();
    this.audio = undefined;
  }
}
