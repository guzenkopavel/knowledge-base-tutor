import {createPcmBuffer, type AudioSegment} from './audio.ts';

type Packet = {samples:Int16Array; rate:number};

/** Received main audio only. Never persist or feed the diagnostic player into the call. */
export class LastReply {
  private packets: Packet[] = [];
  private turn?: number;
  private discarded?: number;
  private seconds = 0;
  private complete = false;
  private clipped = false;
  private player?: AudioContext;

  get available() { return this.packets.length > 0; }
  get partial() { return !this.complete || this.clipped; }
  get duration() { return this.seconds; }

  accept({turnId,segmentId,sampleRate}: Pick<AudioSegment,'turnId'|'segmentId'|'sampleRate'>, samples:Int16Array) {
    if(segmentId<0 || this.discarded===turnId || !samples.length || sampleRate<8000 || sampleRate>96000)return;
    if(this.turn!==turnId){this.reset();this.turn=turnId;}
    this.packets.push({samples,rate:sampleRate});
    this.seconds+=samples.length/sampleRate;
    while(this.seconds>60.000001 || this.packets.length>1500){
      const first=this.packets.shift()!;
      this.seconds-=first.samples.length/first.rate;
      this.clipped=true;
    }
  }

  finish(turnId:number){if(this.turn===turnId)this.complete=true;}
  discard(){const turn=this.turn;this.reset();this.discarded=turn;}
  reset(){
    this.stop();
    this.packets=[];this.turn=undefined;this.discarded=undefined;
    this.seconds=0;this.complete=false;this.clipped=false;
  }
  stop(){
    const player=this.player;
    this.player=undefined;
    if(player)void player.close().catch(()=>{});
  }

  async play(onEnd:()=>void){
    this.stop();
    if(!this.available)return onEnd();
    const context=new AudioContext();
    this.player=context;
    await context.resume();
    if(this.player!==context)return;
    // Join adjacent packets before playback, independently of live scheduling.
    const sources:AudioBufferSourceNode[]=[];
    for(let i=0;i<this.packets.length;){
      const start=i, rate=this.packets[i].rate;
      let length=0;
      while(i<this.packets.length && this.packets[i].rate===rate)length+=this.packets[i++].samples.length;
      const joined=new Int16Array(length);
      let offset=0;
      for(let j=start;j<i;j++){
        joined.set(this.packets[j].samples,offset);
        offset+=this.packets[j].samples.length;
      }
      const source=context.createBufferSource();
      source.buffer=createPcmBuffer(context,joined,rate) as AudioBuffer;
      source.connect(context.destination);
      sources.push(source);
    }
    sources.at(-1)!.onended=()=>{if(this.player===context){this.stop();onEnd();}};
    let at=context.currentTime;
    for(const source of sources){source.start(at);at+=source.buffer!.duration;}
  }
}
