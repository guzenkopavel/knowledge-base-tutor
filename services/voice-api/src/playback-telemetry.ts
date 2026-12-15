import type {PlaybackCursor,ServerEvent} from '@voice/voice-protocol';

type Source={rate:number;issued:number;played:number;playbackId?:number};
// Metadata only: user/output PCM is not persisted in the diagnostic journal.
export class PlaybackTelemetry {
 private sources=new Map<string,Source>();private cursorSeq=0;private refSeq=0;
 private micEnd?:number;private refEnd?:number;
 private references:{start:number;pcm:Buffer;at:number}[]=[];
 private output:{key:string;start:number;pcm:Buffer;rate:number;text:string;at:number}[]=[];private outputSeconds=0;
 private expiry?:ReturnType<typeof setTimeout>;
 constructor(private rate:number,private trace:(name:string,detail:Record<string,number|string>)=>void=()=>{},private now=()=>performance.now()){}
 private prune(){
  const before=this.now()-20000;
  while(this.output.length&&this.output[0].at<=before){const p=this.output.shift()!;this.outputSeconds-=p.pcm.length/2/p.rate;}
  while(this.references.length&&this.references[0].at<=before)this.references.shift();
 }
 private expire(){
  if(this.expiry)return;
  const first=Math.min(this.output[0]?.at??Infinity,this.references[0]?.at??Infinity);
  if(!Number.isFinite(first))return;
  this.expiry=setTimeout(()=>{this.expiry=undefined;this.prune();this.expire();},Math.max(1,first+20000-this.now()));
  this.expiry.unref();
 }
 issue(event:ServerEvent){
  this.prune();
  if(event.type==='audio'){
   const key=`reply:${event.turnId}:${event.segmentId}`,count=Buffer.from(event.pcm,'base64').length/2;
   const source=this.sources.get(key);
   if(source&&source.rate!==event.sampleRate)return;
   this.sources.set(key,{rate:event.sampleRate,issued:(source?.issued??0)+count,played:source?.played??0});
   this.output.push({key,start:source?.issued??0,pcm:Buffer.from(event.pcm,'base64'),rate:event.sampleRate,text:event.text,at:this.now()});
   this.outputSeconds+=count/event.sampleRate;
   while(this.outputSeconds>20&&this.output.length){const expired=this.output.shift()!;this.outputSeconds-=expired.pcm.length/2/expired.rate;}
   while(this.sources.size>64)this.sources.delete(this.sources.keys().next().value!);
   this.expire();
  }
  if(event.type==='listener_audio'){
   this.sources.set(`listener:${event.utteranceId}`,{rate:event.sampleRate,issued:Buffer.from(event.pcm,'base64').length/2,played:0});
  }
  while(this.sources.size>64)this.sources.delete(this.sources.keys().next().value!);
 }
 cursor(event:PlaybackCursor){
  if(event.seq<=this.cursorSeq)return false;
  const s=event.source,key=s.kind==='reply'?`reply:${s.turnId}:${s.segmentId}`:`listener:${s.utteranceId}`;
  const source=this.sources.get(key);
  if(!source||source.rate!==event.sampleRate||event.playedSamples<source.played||event.playedSamples>source.issued)return false;
  if(s.kind==='listener'){
   if(source.playbackId!==undefined&&source.playbackId!==s.playbackId)return false;
   source.playbackId=s.playbackId;
  }
  this.cursorSeq=event.seq;source.played=event.playedSamples;
  this.trace('playback.cursor',{seq:event.seq,source:key,playedSamples:source.played,reason:event.reason});return true;
 }
 capture(start:number,pcm:Buffer){
  if(!pcm.length||pcm.length%2||pcm.length>Math.min(32768,this.rate*.1*2)||start<(this.micEnd??0))return false;
  if(this.micEnd!==undefined&&start!==this.micEnd)this.trace('capture.gap',{startSample:this.micEnd,endSample:start});
  this.micEnd=start+pcm.length/2;return true;
 }
 reference(seq:number,start:number,pcm:Buffer){
  if(seq<=this.refSeq||!pcm.length||pcm.length%2||pcm.length>Math.min(32768,this.rate*.1*2)||start<(this.refEnd??0))return false;
  if(this.refEnd!==undefined&&start!==this.refEnd)this.trace('reference.gap',{startSample:this.refEnd,endSample:start});
  this.prune();this.refSeq=seq;this.refEnd=start+pcm.length/2;this.references.push({start,pcm,at:this.now()});
  while(this.references.length&&this.references[0].start<this.refEnd-this.rate*20)this.references.shift();this.expire();return true;
 }
 get heard(){return new Map([...this.sources].map(([key,s])=>[key,{...s}]));}
 snapshot(turnId:number,segmentId:number){
  this.prune();
  const key=`reply:${turnId}:${segmentId}`,source=this.sources.get(key),parts=this.output.filter(p=>p.key===key);
  if(!source?.played||!parts.length||parts[0].start!==0||source.issued>source.rate*12)return;
  const pcm=Buffer.concat(parts.map(p=>p.pcm));
  if(pcm.length/2!==source.issued)return;
  return {pcm,rate:source.rate,played:source.played,text:parts[0].text};
 }
 clear(){clearTimeout(this.expiry);this.expiry=undefined;this.sources.clear();this.references=[];this.output=[];this.outputSeconds=0;this.micEnd=undefined;this.refEnd=undefined;}
}
