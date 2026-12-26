import assert from 'node:assert/strict'
import {Server,createConnection} from 'node:net'
import {once} from 'node:events'
import {setImmediate} from 'node:timers/promises'
import {pathToFileURL} from 'node:url'
import {join} from 'node:path'
import {WebSocket} from 'ws'
const root=process.env.ROLLBACK_STUDY_ROOT!,repo=process.env.ROLLBACK_STUDY_REPO!,protocol=process.env.STUDY_PROTOCOL!
const {courseServer}=await import(pathToFileURL(join(repo,'services/voice-api/src/course-call.ts')).href)
function deferred(){let resolve!:()=>void;const promise=new Promise<void>(r=>resolve=r);return {resolve,promise}}
const entered=deferred(),resume=deferred(),serverClosed=deferred(),closed=deferred()
async function bridge(body:any):Promise<any>{
 return await new Promise((resolve,reject)=>{
  const s=createConnection(process.env.ROLLBACK_VOICE_SOCKET!);let data=''
  s.setTimeout(5000,()=>s.destroy(Error('timeout')))
  s.on('connect',()=>s.write(JSON.stringify(body)+'\n'))
  s.on('data',part=>{data+=part;if(data.includes('\n')){s.end()
   try{const r=JSON.parse(data.split('\n')[0]);if(!r.ok)throw Error(r.error);resolve(r.body)}catch(e){reject(e)}}})
  s.on('error',reject)
 })
}
const grant=await bridge({})
let inputs=0,ready=0
const ingress=async(event:any)=>{
 const response=await bridge({event})
 if(event.type===protocol+'.open'){entered.resolve();await resume.promise}
 if(event.type===protocol+'.closed')closed.resolve()
 return response
}
const listen=Server.prototype.listen
Server.prototype.listen=function(...args:any[]){
 assert.equal(args[0],0);assert.equal(args[1],'127.0.0.1')
 return listen.call(this,{path:join(root,'wa')}) as any
} as any
const server=courseServer({origin:'http://synthetic.invalid',port:0,inputUrl:'',inputToken:'',
 ingress,liveIngress:ingress,connect:async()=>{inputs++;throw Error('unexpected input')},
 synthesize:async()=>{throw Error('unexpected speech')}})
Server.prototype.listen=listen
server.on('connection',(ws:any)=>ws.once('close',()=>serverClosed.resolve()))
await once(server,'listening')
const ws=new WebSocket('ws+unix://'+join(root,'wa')+':/course.'+protocol.slice(-2),{origin:'http://synthetic.invalid'})
try{
 ws.on('message',r=>{if(JSON.parse(r.toString()).type.endsWith('.ready'))ready++})
 await once(ws,'open')
 ws.send(JSON.stringify({type:protocol+'.open',callId:grant.callId,ticket:grant.ticket}))
 await entered.promise
 const clientClosed=once(ws,'close');ws.close()
 await clientClosed;await serverClosed.promise
 resume.resolve()
 await closed.promise
 await setImmediate()
 assert.equal(inputs,0);assert.equal(ready,0)
}finally{resume.resolve();ws.terminate();server.close()}
