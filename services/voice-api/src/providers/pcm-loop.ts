/** Mono PCM16 LE, 24 kHz. Compare actual waveforms, not repeated words.
 * Local peaks anchor the search even if the repeat isn't frame aligned.
 * A sparse comparison rejects unrelated audio before the more expensive pass.
 */
const frame=240, span=16*frame, maxLag=120*frame;
const size=maxLag+span+frame;
export type LoopHit={lagMs:number; endMs:number; confidence:number};

export class PcmLoopDetector {
  private wave=new Int16Array(size);
  private peaks=new Int32Array(121);
  private samples=0;
  private peak=0;
  private found?:LoopHit;
  private audibleFrames=0;
  get hasSignal(){return this.audibleFrames>=6;}

  push(bytes:Buffer):LoopHit|undefined{
    if(this.found)return this.found;
    for(let i=0;i+1<bytes.length;i+=2){
      const pos=this.samples++, value=bytes.readInt16LE(i);
      this.wave[pos%size]=value;
      if(pos%frame===0 || Math.abs(value)>Math.abs(this.wave[this.peak%size]))this.peak=pos;
      if(this.samples%frame)continue;
      const n=this.samples/frame;
      this.peaks[n%121]=this.peak;
      if(Math.abs(this.wave[this.peak%size])<400)continue;
      this.audibleFrames++;
      if(this.samples<span*2)continue;
      for(let f=16;f<=120 && f<n;f++){
        const lag=this.peak-this.peaks[(n-f)%121];
        if(lag<span || lag>maxLag || this.samples<lag+span)continue;
        if(!this.matches(lag,120,0.985))continue;
        const confidence=this.matches(lag,4,0.998);
        if(confidence){
          this.found={lagMs:Math.round(lag/24),endMs:n*10,confidence};
          return this.found;
        }
      }
    }
  }

  private matches(lag:number,step:number,min:number){
    let xx=0,yy=0,xy=0,low=Infinity,high=0,active=0;
    for(let j=this.samples-span;j<this.samples;j+=frame){
      let power=0;
      for(let i=j;i<j+frame;i+=step){
        const x=this.wave[i%size], y=this.wave[(i-lag)%size];
        power+=x*x;yy+=y*y;xy+=x*y;
      }
      xx+=power;
      if(power>150*150*frame/step)active++;
      low=Math.min(low,power);high=Math.max(high,power);
    }
    // Require varying energy and a substantial voiced interval. A flat note,
    // a click or matching silence should never spend another synthesis request.
    if(active<9 || high<low*4 || !yy || xx<yy*0.04 || xx>yy*4)return 0;
    const similarity=xy/Math.sqrt(xx*yy);
    return similarity>=min ? similarity : 0;
  }
}
