import {WebSocket} from 'ws';
import {z} from 'zod';
const schema=z.object({v:z.literal(1),type:z.literal('alignment'),callId:z.string(),turnId:z.number().int(),segmentId:z.number().int(),revision:z.number().int(),
 status:z.enum(['aligned','uncertain','busy','deadline','unsupported']),prefix:z.string().max(2000).optional(),boundaryMs:z.number().finite().nonnegative().optional(),
 uncertain:z.string().max(2000).optional(),method:z.string().max(100).optional(),matchedWords:z.number().int().nonnegative().optional(),reason:z.string().max(200).optional()}).strict();
export type Alignment=Pick<z.infer<typeof schema>,'status'|'prefix'|'boundaryMs'|'uncertain'|'method'>;
export type AlignRequest={callId:string;turnId:number;segmentId:number;revision:number;pcm:Buffer;rate:number;played:number;text:string};
// Linear resampling is restricted to this optional alignment input. Never touch
// the playback PCM or infer words by scaling the length of the canonical text.
export function alignmentPcm(pcm:Buffer,rate:number){
 if(rate===16000)return pcm;
 const count=Math.floor(pcm.length/2*16000/rate),out=Buffer.alloc(count*2);
 for(let i=0;i<count;i++){const p=i*rate/16000,left=Math.floor(p),fraction=p-left;
  out.writeInt16LE(Math.round(pcm.readInt16LE(left*2)*(1-fraction)+pcm.readInt16LE(Math.min(left+1,pcm.length/2-1)*2)*fraction),i*2);}
 return out;
}
export function alignPlayback(url:string,token:string,request:AlignRequest,signal:AbortSignal):Promise<Alignment>{
 return new Promise(resolve=>{
  if(signal.aborted){resolve({status:'unsupported'});return;}
  const pcm=alignmentPcm(request.pcm,request.rate),played=Math.floor(request.played*16000/request.rate);
  if(!pcm.length||pcm.length>384000||played>pcm.length/2){resolve({status:'unsupported'});return;}
  const ws=new WebSocket(url+'/v1/align-playback',{headers:{Authorization:`Bearer ${token}`},maxPayload:16384,handshakeTimeout:1000});let done=false;
  const finish=(result:Alignment)=>{if(done)return;done=true;clearTimeout(timer);signal.removeEventListener('abort',abort);
   if(ws.readyState===WebSocket.CONNECTING)ws.terminate();else ws.close();resolve(result);};
  const abort=()=>finish({status:'unsupported'}),timer=setTimeout(()=>finish({status:'deadline'}),2500);
  signal.addEventListener('abort',abort,{once:true});
  ws.on('open',()=>{
   const {callId,turnId,segmentId,revision,text}=request;
   ws.send(JSON.stringify({v:1,type:'align',callId,turnId,segmentId,revision,text,sampleRate:16000,playedSamples:played,bytes:pcm.length}));
   for(let at=0;at<pcm.length;at+=32768)ws.send(pcm.subarray(at,at+32768));
   ws.send(JSON.stringify({v:1,type:'end'}));
  });
  ws.on('message',raw=>{try{
   const result=schema.parse(JSON.parse(raw.toString()));
   if(result.callId!==request.callId||result.turnId!==request.turnId||result.segmentId!==request.segmentId||result.revision!==request.revision
    ||result.boundaryMs!==undefined&&result.boundaryMs>played/16||result.prefix&&!request.text.startsWith(result.prefix))throw new Error('Stale alignment');
   finish(result);
  }catch{finish({status:'unsupported'});}});
  ws.on('error',()=>finish({status:'unsupported'}));ws.on('close',()=>finish({status:'unsupported'}));
 });
}
