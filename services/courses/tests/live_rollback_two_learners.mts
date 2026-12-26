import assert from 'node:assert/strict'
import {Server,createConnection} from 'node:net'
import {once} from 'node:events'
import {setTimeout as delay} from 'node:timers/promises'
import {pathToFileURL} from 'node:url'
import {join} from 'node:path'
import {WebSocket} from 'ws'
const root=process.env.ROLLBACK_STUDY_ROOT!,repo=process.env.ROLLBACK_STUDY_REPO!
const protocol=process.env.STUDY_PROTOCOL!,v=protocol.slice(-2)
assert.ok(['course.v1','course.v2'].includes(protocol))
const {courseServer}=await import(pathToFileURL(join(repo,'services/voice-api/src/course-call.ts')).href)
async function bridge(body:any):Promise<any>{
  return await new Promise((resolve,reject)=>{
    const s=createConnection(process.env.ROLLBACK_VOICE_SOCKET!)
    let data=''
    s.setTimeout(5000,()=>s.destroy(Error('timeout')))
    s.on('connect',()=>s.write(JSON.stringify(body)+'\n'))
    s.on('data',part=>{data+=part;if(data.includes('\n')){
      s.end();try{const x=JSON.parse(data.split('\n')[0]);if(!x.ok)throw Error(x.error);resolve(x.body)}catch(e){reject(e)}
    }})
    s.on('error',reject)
  })
}
async function until(fn:()=>boolean){
  for(let i=0;i<400;i++){if(fn())return;await delay(10)}
  throw Error('timeout')
}
let marker=1
const events:any[][]=[[],[]]
const route=async(i:number,event:any)=>{events[i].push(event);return await bridge({index:i,event})}
const listen=Server.prototype.listen
Server.prototype.listen=function(...args:any[]){
  assert.equal(args[0],0);assert.equal(args[1],'127.0.0.1')
  return listen.call(this,{path:join(root,'w2')}) as any
} as any
const server=courseServer({origin:'http://synthetic.invalid',port:0,inputUrl:'',inputToken:'',
  ingress:async(e:any)=>route(e.callId===grants[0].callId?0:1,e),
  liveIngress:async(e:any)=>route(e.callId===grants[0].callId?0:1,e),
  connect:async()=>({version:2,sendAudio(){},mute(){},close(){}}),
  synthesize:async()=>Buffer.alloc(4800,marker),
  liveSynth:async()=>Buffer.alloc(4800,marker)})
Server.prototype.listen=listen
await once(server,'listening')
const grants=await Promise.all([0,1].map(index=>bridge({index})))
const sockets:WebSocket[]=[]
const outputs:any[][]=[[],[]]
try{
  for(let i=0;i<2;i++){
    const ws=new WebSocket('ws+unix://'+join(root,'w2')+':/course.'+v,{origin:'http://synthetic.invalid'})
    sockets.push(ws);ws.on('message',r=>outputs[i].push(JSON.parse(r.toString())))
    await once(ws,'open')
    ws.send(JSON.stringify({type:protocol+'.open',callId:grants[i].callId,ticket:grants[i].ticket}))
    await until(()=>outputs[i].some(x=>x.type===protocol+'.ready'))
  }
  for(let i=0;i<2;i++){
    marker=i+1
    const g=grants[i]
    sockets[i].send(JSON.stringify(v==='v1'?{type:protocol+'.speak',deliveryId:g.deliveryId,voice:'auto'}:
      {type:protocol+'.speak',requestId:'r'+i,deliveryId:g.deliveryId,contentRev:g.contentRev,voice:'auto'}))
    await until(()=>outputs[i].some(x=>x.type===protocol+'.audio'))
    const first=outputs[i].find(x=>x.type===protocol+'.audio')
    assert.ok(Buffer.from(first.pcm,'base64').every((x:number)=>x===i+1))
  }
  await bridge({index:0,control:'A'})
  await delay(50)
  await bridge({index:0,control:process.env.STUDY_VARIANT==='D'?'D':'A'})
  if(v==='v2')assert.ok(outputs.every(es=>es.filter(e=>e.type===protocol+'.speaking').length===1))
  else assert.ok(events.every(es=>es.filter(e=>e.type===protocol+'.speak').length===1))
  const audio=(i:number)=>outputs[i].filter(x=>x.type===protocol+'.audio')
  const ack=(i:number,frame:any)=>sockets[i].send(JSON.stringify({type:protocol+'.played',
    ...(v==='v2'?{requestId:'r'+i}:{}),playbackId:frame.playbackId,segment:frame.segment,
    playedSamples:Buffer.from(frame.pcm,'base64').length/2}))
  ack(1,audio(0)[0]);await delay(80)
  assert.equal(events[1].filter(e=>e.type===protocol+'.playback').length,0)
  for(let i=0;i<2;i++){
    const sent=new Set<string>()
    await until(()=>{
      for(const frame of audio(i)){
        assert.ok(Buffer.from(frame.pcm,'base64').every((x:number)=>x===i+1))
        const key=frame.playbackId+':'+frame.segment
        if(!sent.has(key)){sent.add(key);ack(i,frame)}
      }
      return events[i].some(e=>e.type===protocol+'.playback'&&e.complete)
    })
  }
}finally{
  for(const ws of sockets){if(ws.readyState===WebSocket.OPEN){const end=once(ws,'close');ws.close();await end}else ws.terminate()}
  server.close()
}
