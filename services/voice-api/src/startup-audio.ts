/** Compatibility for clients that start the microphone before the worker is ready. */
export class StartupAudio{
  private queue:{data:Buffer;sample?:number}[]=[];
  private bytes=0;
  private timer?:ReturnType<typeof setTimeout>;
  private sink?:(data:Buffer,sample?:number)=>void;
  private next?:number;
  constructor(private rate:number,private fail:()=>void){}
  push(data:Buffer,sample?:number){
    if(this.sink&&!this.timer&&!this.queue.length){this.sink(data,sample);return;}
    if(sample!==undefined&&this.next!==undefined&&sample!==this.next){this.clear();this.fail();return;}
    this.next=sample===undefined?undefined:sample+data.length/2;
    if(this.bytes+data.length>this.rate*3){this.clear();this.fail();return;}
    this.queue.push({data:Buffer.from(data),sample});this.bytes+=data.length;
  }
  attach(sink:(data:Buffer,sample?:number)=>void){
    this.sink=sink;
    this.drain();
  }
  clear(){
    clearTimeout(this.timer);this.timer=undefined;this.queue=[];this.bytes=0;this.next=undefined;
  }
  private drain(){
    this.timer=undefined;
    const frame=this.queue.shift();
    if(!frame||!this.sink)return;
    this.bytes-=frame.data.length;
    this.timer=setTimeout(()=>this.drain(),Math.max(1,Math.ceil(frame.data.length*1000/(this.rate*2*1.2))));
    this.sink(frame.data,frame.sample);
  }
}
