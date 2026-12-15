import type { AudioTrace } from '@voice/voice-protocol/diagnostics';
import type {PlaybackCursor} from '@voice/voice-protocol';
type Cursor=Omit<PlaybackCursor,'type'|'seq'>;
export type AudioSegment = {
  turnId: number;
  segmentId: number;
  pcm: string;
  sampleRate: number;
  text: string;
};

export type AudioBufferLike = {
  getChannelData(channel: number): Float32Array;
};

export type AudioSourceLike = {
  buffer: AudioBufferLike | null;
  onended: ((event: Event) => void) | null;
  connect(node: unknown): void;
  start(when?: number): void;
  stop(): void;
};

export type AudioContextLike = {
  sampleRate: number;
  currentTime: number;
  destination: unknown;
  createBuffer(channels: number, length: number, sampleRate: number): AudioBufferLike;
  createBufferSource(): AudioSourceLike;
  close(): Promise<void> | void;
};

export function base64ToInt16(base64: string): Int16Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  const result = new Int16Array(Math.floor(bytes.length / 2));
  for (let index = 0; index < result.length; index += 1) {
    result[index] = (bytes[index * 2 + 1] << 8) | bytes[index * 2];
  }
  return result;
}

export function createPcmBuffer(context: AudioContextLike, pcm: Int16Array, sampleRate: number): AudioBufferLike {
  const buffer = context.createBuffer(1, pcm.length, sampleRate);
  const channel = buffer.getChannelData(0);
  for (let index = 0; index < pcm.length; index += 1) channel[index] = pcm[index] / 32768;
  return buffer;
}

export class AudioPlayer {
  private scheduled = new Map<AudioSourceLike, {segment:AudioSegment;pcm:Int16Array;startAt:number;offset:number}>();
  private tails:{segment:AudioSegment;pcm:Int16Array;offset:number}[]=[];
  private issuedSamples=new Map<number,number>();private playedSamples=new Map<number,number>();
  private reportedSamples=new Map<number,number>();
  private paused=false; private controlId=0;
  private nextStartAt = 0;
  private activeTurnId?: number;
  private completedSegments = new Map<number, string>();
  private acknowledged = new Set<number>();
  private receivedSegments = new Map<number, AudioSegment>();
  private turnEnded = false;
  private doneSent = false;
  private closed = false;
  private tracedSegments=new Set<number>();
  private startedSegments=new Set<number>();private startTimers=new Set<ReturnType<typeof setTimeout>>();
  private receivedMs=0;private reportedMs=-1;private progressTimer?:ReturnType<typeof setInterval>;

  constructor(
    private readonly context: AudioContextLike,
    private readonly callbacks: {
      onReplyPcm?: CallAudioCallbacks['onReplyPcm'];
      onSegmentPlayed?: (segment: AudioSegment) => void;
      onPlaybackDone?: (turnId: number) => void;
      onPlaybackProgress?: (turnId: number, playedMs: number) => void;
      onCursor?: (cursor:Cursor)=>void;
      onTrace?: AudioTrace;
      onPlaybackError?: (message:string)=>void;
    } = {},
    private readonly destination:unknown=context.destination,
  ) {}

  get isClosed() { return this.closed; }

  startTurn(turnId: number) {
    if (this.activeTurnId === turnId || this.closed) return;
    this.stopCurrent();
    this.activeTurnId = turnId;
    this.completedSegments.clear(); this.acknowledged.clear(); this.receivedSegments.clear();
    this.issuedSamples.clear();this.playedSamples.clear();
    this.reportedSamples.clear();
    this.turnEnded = false; this.doneSent = false;
    this.receivedMs=0;this.reportedMs=-1;
    this.tracedSegments.clear();this.startedSegments.clear();
  }

  play(segment: AudioSegment): boolean {
    if (this.closed || this.activeTurnId !== segment.turnId) return false;
    this.receivedSegments.set(segment.segmentId, segment);
    const pcm=base64ToInt16(segment.pcm);
    if(this.queuedDurationMs()+pcm.length/segment.sampleRate*1000>30000.001){
      this.callbacks.onTrace?.('playback.overflow',{turnId:segment.turnId});
      this.interrupt();this.callbacks.onPlaybackError?.('Очередь голоса переполнена. Повторите звонок.');return false;
    }
    const offset=this.issuedSamples.get(segment.segmentId)??0;this.issuedSamples.set(segment.segmentId,offset+pcm.length);
    if(this.paused)this.tails.push({segment,pcm,offset});else this.schedule(segment,pcm,offset);
    this.callbacks.onReplyPcm?.(segment,pcm);
    this.receivedMs+=pcm.length/segment.sampleRate*1000;
    if((this.callbacks.onPlaybackProgress||this.callbacks.onCursor)&&!this.progressTimer)this.progressTimer=setInterval(()=>this.reportProgress(),250);
    return true;
  }

  endSegment(turnId: number, segmentId: number, text: string) {
    if (turnId !== this.activeTurnId) return;
    this.completedSegments.set(segmentId, text); this.checkCompletion();
  }
  endTurn(turnId: number) {
    if (turnId !== this.activeTurnId) return;
    this.turnEnded = true; this.checkCompletion();
  }
  interrupt() { this.stopCurrent(); this.activeTurnId = undefined; }
  private queuedSamples(){
    return this.tails.reduce((n,c)=>n+c.pcm.length,0)+[...this.scheduled.values()].reduce((n,c)=>n+Math.max(0,c.pcm.length-Math.max(0,Math.floor((this.context.currentTime-c.startAt)*c.segment.sampleRate))),0);
  }
  private queuedDurationMs(){
    return this.tails.reduce((n,c)=>n+c.pcm.length/c.segment.sampleRate*1000,0)+[...this.scheduled.values()].reduce((n,c)=>n+Math.max(0,c.pcm.length/c.segment.sampleRate-Math.max(0,this.context.currentTime-c.startAt))*1000,0);
  }
  private reportProgress(){
    this.reportCursors('progress');
    if(this.activeTurnId===undefined||!this.callbacks.onPlaybackProgress)return;
    const playedMs=Math.max(this.reportedMs,Math.floor(this.receivedMs-this.queuedDurationMs()+0.000001));
    if(playedMs===this.reportedMs)return;
    this.reportedMs=playedMs;this.callbacks.onPlaybackProgress(this.activeTurnId,playedMs);
  }
  private reportCursors(reason:Cursor['reason'],onlyId?:number){
    if(this.activeTurnId===undefined||!this.callbacks.onCursor)return;
    for(const chunk of this.scheduled.values()){
      if(this.context.currentTime<chunk.startAt)continue;
      const n=chunk.offset+Math.min(chunk.pcm.length,Math.max(0,Math.floor((this.context.currentTime-chunk.startAt)*chunk.segment.sampleRate)));
      this.playedSamples.set(chunk.segment.segmentId,Math.max(this.playedSamples.get(chunk.segment.segmentId)??0,n));
    }
    for(const [segmentId,playedSamples] of this.playedSamples){
      if(onlyId!==undefined&&segmentId!==onlyId)continue;
      if(reason==='progress'&&this.reportedSamples.get(segmentId)===playedSamples)continue;
      const segment=this.receivedSegments.get(segmentId);if(!segment)continue;
      this.callbacks.onCursor({source:{kind:'reply',turnId:this.activeTurnId,segmentId},playedSamples,sampleRate:segment.sampleRate,reason});
      this.reportedSamples.set(segmentId,playedSamples);
    }
  }
  pause(turnId:number,controlId:number):number {
    if(this.closed||turnId!==this.activeTurnId||controlId<=this.controlId)return 0;
    this.controlId=controlId;if(this.paused)return this.queuedSamples();
    this.reportCursors('pause');
    this.paused=true;
    for(const [source,chunk] of this.scheduled){
      const offset=Math.min(chunk.pcm.length,Math.max(0,Math.floor((this.context.currentTime-chunk.startAt)*chunk.segment.sampleRate)));
      source.onended=null;source.stop();
      const pcm=chunk.pcm.slice(offset);if(pcm.length)this.tails.push({segment:chunk.segment,pcm,offset:chunk.offset+offset});
    }
    this.scheduled.clear();this.nextStartAt=0;
    this.reportProgress();
    const queuedSamples=this.queuedSamples();this.callbacks.onTrace?.('playback.paused',{turnId,controlId,queuedSamples});return queuedSamples;
  }
  resume(turnId:number,controlId:number):number {
    if(this.closed||turnId!==this.activeTurnId||controlId<=this.controlId)return 0;
    this.controlId=controlId;this.paused=false;
    const tails=this.tails;this.tails=[];
    for(const c of tails)this.schedule(c.segment,c.pcm,c.offset);
    this.checkCompletion();const queuedSamples=this.queuedSamples();
    this.callbacks.onTrace?.('playback.resumed',{turnId,controlId,queuedSamples});return queuedSamples;
  }
  private checkCompletion() {
    this.reportProgress();
    if(this.paused)return;
    for (const [id, text] of this.completedSegments) {
      if (this.acknowledged.has(id) || [...this.scheduled.values()].some(s => s.segment.segmentId === id)) continue;
      const segment = this.receivedSegments.get(id);
      if (segment) { this.acknowledged.add(id);this.reportCursors('end',id); this.callbacks.onSegmentPlayed?.({...segment, text}); }
    }
    if (this.turnEnded && !this.scheduled.size && !this.doneSent && this.activeTurnId !== undefined) {
      this.doneSent = true; this.callbacks.onPlaybackDone?.(this.activeTurnId);
      clearInterval(this.progressTimer);this.progressTimer=undefined;
    }
  }

  close() {
    if (this.closed) return;
    this.stopCurrent();
    this.closed = true;
    void this.context.close();
  }

  private schedule(segment: AudioSegment, pcm:Int16Array,offset:number) {
    if (!pcm.length) return;
    const source = this.context.createBufferSource();
    source.buffer = createPcmBuffer(this.context, pcm, segment.sampleRate);
    source.connect(this.destination);
    source.onended = () => {
      if(this.scheduled.has(source))this.playedSamples.set(segment.segmentId,Math.max(this.playedSamples.get(segment.segmentId)??0,offset+pcm.length));
      if (!this.scheduled.delete(source)) return;
      this.checkCompletion();
    };
    // The audio clock, not delayed main-thread onended events, joins PCM chunks.
    // Buffer 80 ms only at startup/underrun; consecutive chunks stay sample-contiguous.
    const now = this.context.currentTime;
    const startAt = this.nextStartAt > now ? this.nextStartAt : now + 0.08;
    if(this.nextStartAt>0 && this.nextStartAt<=now)this.callbacks.onTrace?.('playback.underrun',{turnId:segment.turnId,segmentId:segment.segmentId,gapMs:Math.round((startAt-this.nextStartAt)*1000)});
    if(!this.tracedSegments.has(segment.segmentId)){
      this.tracedSegments.add(segment.segmentId);
      this.callbacks.onTrace?.('playback.scheduled',{turnId:segment.turnId,segmentId:segment.segmentId,startDelayMs:Math.round((startAt-now)*1000),sampleRate:segment.sampleRate});
    }
    this.nextStartAt = startAt + pcm.length / segment.sampleRate;
    this.scheduled.set(source, {segment,pcm,startAt,offset});
    if(this.callbacks.onTrace&&!this.startedSegments.has(segment.segmentId)){
      const timer=setTimeout(()=>{
        this.startTimers.delete(timer);
        if(this.activeTurnId!==segment.turnId||this.paused||!this.scheduled.has(source)||this.startedSegments.has(segment.segmentId)||this.context.currentTime<startAt)return;
        this.startedSegments.add(segment.segmentId);
        this.callbacks.onTrace?.('playback.started',{turnId:segment.turnId,segmentId:segment.segmentId,measurementDelayMs:Math.round((this.context.currentTime-startAt)*1000)});
      },Math.max(1,Math.ceil((startAt-now)*1000)+5));this.startTimers.add(timer);
    }
    source.start(startAt);
  }

  private stopCurrent() {
    this.reportCursors('cancel');
    clearInterval(this.progressTimer);this.progressTimer=undefined;
    for(const timer of this.startTimers)clearTimeout(timer);this.startTimers.clear();
    if(this.scheduled.size)this.callbacks.onTrace?.('playback.interrupt',{turnId:this.activeTurnId??0,chunks:this.scheduled.size,remainingMs:Math.round(Math.max(0,this.nextStartAt-this.context.currentTime)*1000)});
    for (const source of this.scheduled.keys()) {
      source.onended = null;
      source.stop();
    }
    this.scheduled.clear();this.tails=[];this.paused=false;
    this.nextStartAt = 0;
  }
}

export type CallAudioCallbacks = {
  onReplyPcm?: (segment:AudioSegment,samples:Int16Array)=>void;
  onPlaybackError?: (message:string)=>void;
  onTrace?: AudioTrace;
  onMicrophoneFrame?: (pcm: Int16Array,startSample?:number) => void;
  onReference?: (pcm:Int16Array,startSample:number)=>void;
  onCursor?: (cursor:Cursor)=>void;
  onLocalSpeech?: () => void;
  onSegmentPlayed?: (segment: AudioSegment) => void;
  onPlaybackDone?: (turnId: number) => void;
  onPlaybackProgress?: (turnId: number, playedMs: number) => void;
};

export class CallAudio {
  private context?: AudioContext;
  private stream?: MediaStream;
  private worklet?: AudioWorkletNode;
  private microphone?: MediaStreamAudioSourceNode;
  private silence?: GainNode;
  private closed=false;
  private muted = false;
  private player?: AudioPlayer;
  private listenerSource?: AudioBufferSourceNode;
  private output?:GainNode;private referenceEnabled=false;
  private listenerCursor?:{utteranceId:number;playbackId:number;start:number;count:number;rate:number};
  private listenerPlaybackId=0;

  playListener(pcm:string, rate:number,utteranceId=1) {
    const ctx=this.context;
    if(!ctx || ctx.state!=='running' || this.closed || this.muted || this.listenerSource)return false;
    const samples=base64ToInt16(pcm);
    if(!samples.length || samples.length>rate*1.5)return false;
    const buffer=ctx.createBuffer(1,samples.length,rate);
    const channel=buffer.getChannelData(0);
    // Quarter amplitude with short ramped edges. The capture graph stays live.
    const ramp=Math.max(1,Math.round(rate*.012));
    for(let i=0;i<samples.length;i++)channel[i]=samples[i]/32768*.25*Math.min(1,i/ramp,(samples.length-1-i)/ramp);
    const source=ctx.createBufferSource();
    source.buffer=buffer;source.connect(this.output??ctx.destination);
    this.listenerCursor={utteranceId,playbackId:++this.listenerPlaybackId,start:ctx.currentTime,count:samples.length,rate};
    source.onended=()=>{this.reportListener('end');source.disconnect();if(this.listenerSource===source){this.listenerSource=undefined;this.listenerCursor=undefined;}};
    source.start();this.listenerSource=source;this.reportListener('progress');
    return true;
  }
  private stopListener(){
    if(!this.listenerSource)return;
    this.reportListener('cancel');this.listenerSource.onended=null;this.listenerSource.stop();this.listenerSource.disconnect();this.listenerSource=undefined;this.listenerCursor=undefined;
  }
  private reportListener(reason:Cursor['reason']){const c=this.listenerCursor;if(c&&this.context)this.callbacks.onCursor?.({source:{kind:'listener',utteranceId:c.utteranceId,playbackId:c.playbackId},playedSamples:Math.min(c.count,Math.max(0,Math.floor((this.context.currentTime-c.start)*c.rate))),sampleRate:c.rate,reason});}
  enableReference(enabled:boolean){this.referenceEnabled=enabled;this.worklet?.port.postMessage({type:'reference',enabled});}

  constructor(private readonly callbacks: CallAudioCallbacks = {}) {}

  get sampleRate() { return this.context ? 24000 : 0; }
  get active() { return Boolean(this.context); }

  async start() {
    if (this.context || this.closed) throw new Error('Audio session is already active or closed');
    // Prefer 24 kHz; the worklet also converts both channels if a device uses
    // another context rate. Output buffers keep each provider's native rate.
    const context = new AudioContext({ sampleRate: 24000 });
    this.context = context;
    context.onstatechange=()=>{if(!this.closed)this.callbacks.onTrace?.('audio.state',{state:context.state});};
    await context.resume();
    await context.audioWorklet.addModule('/capture-worklet.js');
    if (this.closed) return;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (this.closed) { stream.getTracks().forEach(track=>track.stop()); return; }
    this.stream=stream;
    const track=stream.getAudioTracks()[0];const settings=track.getSettings();
    this.callbacks.onTrace?.('audio.ready',{
      contextRate:context.sampleRate,captureRate:settings.sampleRate??0,channels:settings.channelCount??0,
      echoCancellation:settings.echoCancellation??'unknown',noiseSuppression:settings.noiseSuppression??'unknown',
      autoGainControl:settings.autoGainControl??'unknown',device:track.label.slice(0,250),state:context.state,
    });
    track.addEventListener('ended',()=>this.callbacks.onTrace?.('microphone.ended',{}));
    track.addEventListener('mute',()=>this.callbacks.onTrace?.('microphone.muted',{muted:true}));
    track.addEventListener('unmute',()=>this.callbacks.onTrace?.('microphone.muted',{muted:false}));
    const worklet = new AudioWorkletNode(context, 'capture-processor',{numberOfInputs:2});
    worklet.port.postMessage({type:'mute',muted:this.muted});
    worklet.port.postMessage({type:'reference',enabled:this.referenceEnabled});
    worklet.port.onmessage = (event: MessageEvent) => {
      if (event.data?.type === 'pcm' && !this.closed){
        this.callbacks.onMicrophoneFrame?.(event.data.pcm as Int16Array,event.data.startSample);
        if(event.data.reference)this.callbacks.onReference?.(event.data.reference as Int16Array,event.data.startSample);
        this.reportListener('progress');
      }
      if (event.data?.type === 'speech' && !this.muted) this.callbacks.onLocalSpeech?.();
    };
    this.microphone = context.createMediaStreamSource(this.stream);
    this.microphone.connect(worklet);
    this.silence = context.createGain(); this.silence.gain.value = 0;
    worklet.connect(this.silence); this.silence.connect(context.destination);
    this.worklet = worklet;
    this.output=context.createGain();this.output.connect(context.destination);this.output.connect(worklet,0,1);
    this.player = new AudioPlayer(context, {
      onReplyPcm:this.callbacks.onReplyPcm,
      onTrace:this.callbacks.onTrace,
      onCursor:this.callbacks.onCursor,
      onPlaybackError:this.callbacks.onPlaybackError,
      onSegmentPlayed: segment => this.callbacks.onSegmentPlayed?.(segment),
      onPlaybackDone: turnId => this.callbacks.onPlaybackDone?.(turnId),
      onPlaybackProgress: (turnId,playedMs) => this.callbacks.onPlaybackProgress?.(turnId,playedMs),
    },this.output);
  }

  startTurn(turnId: number) { this.player?.startTurn(turnId); }
  play(segment: AudioSegment) { this.stopListener();return this.player?.play(segment) ?? false; }
  endSegment(turnId: number, segmentId: number, text: string) { this.player?.endSegment(turnId, segmentId, text); }
  endTurn(turnId: number) { this.player?.endTurn(turnId); }
  interrupt() { this.stopListener();this.player?.interrupt(); }
  pause(turnId:number,controlId:number){return this.player?.pause(turnId,controlId)??0;}
  resume(turnId:number,controlId:number){return this.player?.resume(turnId,controlId)??0;}
  setMuted(muted: boolean) {
    if(muted)this.stopListener();
    this.muted = muted;
    this.worklet?.port.postMessage({ type: 'mute', muted });
  }

  close() {
    if(this.closed)return;this.closed=true;
    this.stopListener();this.player?.close();
    this.worklet?.disconnect();
    this.microphone?.disconnect();
    this.silence?.disconnect();
    this.output?.disconnect();
    this.stream?.getTracks().forEach(track => track.stop());
    if (!this.player) void this.context?.close();
    this.context = undefined;
    this.stream = undefined;
    this.worklet = undefined;
    this.microphone = undefined;
  }
}
