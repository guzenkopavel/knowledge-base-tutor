import type { SpeechChunk } from './providers/types.ts';

/** Cumulative audio time, not wall time: a paused or suspended player grants no credit. */
export class PlaybackWindow {
  private sentMs = 0;
  private playedMs = 0;
  private lastProgressAt?:number;
  private wake?: () => void;
  private queue:Promise<unknown> = Promise.resolve();

  private controller=new AbortController();
  private signal:AbortSignal;
  private timer?:ReturnType<typeof setTimeout>;
  private paused=false;
  private finished=false;
  private legacyEnd=0;
  private pauseAt=0;

  constructor(signal: AbortSignal, private send: (chunk: SpeechChunk) => void,
    private stalled?:()=>void,private flow=true) {
    this.signal=AbortSignal.any([signal,this.controller.signal]);
    this.signal.addEventListener('abort',()=>clearTimeout(this.timer),{once:true});
  }
  private arm(){
    clearTimeout(this.timer);this.timer=undefined;
    if(this.signal.aborted)return;
    const queued=this.sentMs-this.playedMs;
    if(!this.paused&&!this.finished&&(!this.flow||queued<1))return;
    const remaining=this.flow?0:Math.max(0,this.legacyEnd-performance.now());
    this.timer=setTimeout(()=>{
      this.controller.abort(new DOMException('Playback made no progress','PlaybackTimeout'));
      this.stalled?.();
    },this.paused?15000:remaining+3000);
    this.timer.unref?.();
  }
  pause(paused:boolean){
    if(this.paused===paused)return;
    this.paused=paused;
    if(paused)this.pauseAt=performance.now();
    else if(this.legacyEnd)this.legacyEnd+=performance.now()-this.pauseAt;
    this.arm();
  }
  finish(){
    this.finished=true;
    if(!this.timer)this.arm();
  }
  close(){this.controller.abort();}


  // Reserve only audio backed by advancing client acks. Elapsed wall time
  // reduces the estimate even when the next progress message is delayed.
  remainingMs(){
    if(!this.flow || this.paused || this.signal.aborted || this.lastProgressAt===undefined)return 0;
    return Math.max(0,this.sentMs-this.playedMs-(performance.now()-this.lastProgressAt));
  }

  progress(playedMs: number) {
    if (!this.flow || this.signal.aborted || !Number.isFinite(playedMs) || playedMs <= this.playedMs || playedMs > this.sentMs + 0.001) return false;
    this.playedMs = playedMs;
    this.lastProgressAt=performance.now();
    if(!this.paused)this.arm();
    this.wake?.();
    return true;
  }

  write(chunk: SpeechChunk,beforeFirstSend?:()=>boolean,authorizePacket?:()=>Promise<void>,packetMs:100|1000=100): Promise<boolean> {
    const pending = this.queue.then(async () => {
      this.signal.throwIfAborted();
      if(!this.flow){
        if(authorizePacket){await authorizePacket();this.signal.throwIfAborted();}
        if(beforeFirstSend&&!beforeFirstSend())return false;
        this.legacyEnd=Math.max(this.legacyEnd,this.paused?this.pauseAt:performance.now())+Buffer.byteLength(chunk.pcm,'base64')*500/chunk.sampleRate;
        this.send(chunk);return true;
      }
      const pcm = Buffer.from(chunk.pcm, 'base64');
      const packetBytes = Math.max(2, Math.floor(chunk.sampleRate * (authorizePacket?100:packetMs) / 1000) * 2);
      for (let offset = 0; offset < pcm.length; offset += packetBytes) {
        const packet = pcm.subarray(offset, offset + packetBytes);
        const durationMs = packet.length / 2 / chunk.sampleRate * 1000;
        // Protected speech keeps at most two 100 ms packets outstanding. The
        // entitlement check must happen after any wait for actual playout.
        while (this.sentMs + durationMs - this.playedMs > (authorizePacket?200.001:5000.001)) await this.waitForProgress();
        this.signal.throwIfAborted();
        if(authorizePacket)await authorizePacket();
        this.signal.throwIfAborted();
        if(offset===0&&beforeFirstSend&&!beforeFirstSend())return false;
        this.sentMs += durationMs;
        if(!this.timer)this.arm();
        this.send({ ...chunk, pcm: packet.toString('base64') });
      }
      return true;
    });
    this.queue = pending;
    void pending.catch(() => {});
    return pending;
  }

  private waitForProgress() {
    this.signal.throwIfAborted();
    return new Promise<void>((resolve, reject) => {
      const cleanup = () => { this.wake = undefined; this.signal.removeEventListener('abort', abort); };
      const abort = () => { cleanup(); reject(this.signal.reason); };
      this.wake = () => { cleanup(); resolve(); };
      this.signal.addEventListener('abort', abort, { once: true });
    });
  }
}
