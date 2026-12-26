import {once} from 'node:events'
import {createConnection} from 'node:net'
import {setTimeout as delay} from 'node:timers/promises'
import {pathToFileURL} from 'node:url'
import assert from 'node:assert/strict'
import {WebSocket} from 'ws'
import {randomUUID} from 'node:crypto'
import {lstatSync, realpathSync} from 'node:fs'
import {join} from 'node:path'
const study=process.env.ROLLBACK_STUDY_ROOT
assert.ok(process.env.ROLLBACK_STUDY_ISOLATED==='1' && study && realpathSync(study)===study)
assert.equal(process.env.ROLLBACK_VOICE_SOCKET,join(study,'b'))
const sock=lstatSync(join(study,'b'))
assert.ok(sock.isSocket() && sock.uid===process.getuid?.() && (sock.mode & 0o077)===0)
const root=process.env.ROLLBACK_STUDY_REPO!
const {courseServer}=await import(pathToFileURL(root+'/services/voice-api/src/course-call.ts').href)
const {courseOutput}=await import(pathToFileURL(root+'/packages/voice-protocol/course-v2.ts').href)
async function bridge(body:unknown):Promise<any>{
  return await new Promise((resolve,reject)=>{
    const s=createConnection(process.env.ROLLBACK_VOICE_SOCKET!)
    let data=''
    s.setTimeout(7000,()=>s.destroy(Error('bridge timeout')))
    s.on('connect',()=>s.write(JSON.stringify(body)+'\n'))
    s.on('data',part=>{data+=part.toString();if(data.includes('\n')){
      s.end()
      try{const reply=JSON.parse(data.split('\n')[0]);if(!reply.ok)throw Error('bridge '+reply.error);resolve(reply.body)}
      catch(e){reject(e)}
    }})
    s.on('error',reject)
  })
}
const control=(control:string)=>bridge({control})
const {PilotCalls}=await import(pathToFileURL(root+'/services/voice-api/src/providers/course-pilot.ts').href)
const pilot=new PilotCalls(()=>{throw Error('Cloud forbidden')})
let spoken=''
const events:any[]=[]
let emit:(e:any)=>void=()=>assert.fail()
let synth=0
const server=courseServer({pilot,origin:'http://127.0.0.1:8123',port:0,inputUrl:'',inputToken:'',
  ingress:async()=>assert.fail(),
  liveIngress:async(event:any)=>{events.push(event);const reply=await bridge({event});
    if(event.type==='course.v2.speak' && reply.text) spoken=reply.text
    return reply},
  connect:async(o:any)=>{emit=o.onEvent;return {version:2,sendAudio(){},mute(){},close(){}}},
  liveSynth:async()=>{synth++;return Buffer.alloc(4800)}})
await once(server,'listening')
const address=server.address()
assert.ok(address && typeof address!=='string')
async function until(fn:()=>boolean){
  for(let i=0;i<500;i++){if(fn())return;await delay(10)}
  throw Error('timeout')
}
async function open(endpoint:string){
  const grant=await control('ticket')
  assert.equal(grant.endpoint,endpoint)
  const ws=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v2',{origin:'http://127.0.0.1:8123'})
  const outputs:any[]=[]
  ws.on('message',raw=>outputs.push(courseOutput.parse(JSON.parse(raw.toString()))))
  await once(ws,'open')
  ws.send(JSON.stringify({type:'course.v2.open',callId:grant.callId,ticket:grant.ticket}))
  await until(()=>outputs.some(x=>x.type==='course.v2.ready'))
  assert.deepEqual(pilot.select({callId:grant.callId,profile:'L',revision:0,slot:randomUUID()}),
                   {profile:'L',revision:1})
  return {ws,outputs,grant}
}
async function close(ws:WebSocket){const done=once(ws,'close');ws.close();await done}
const base={v:1,callId:'synthetic',seq:1,audioMs:100,utteranceId:1}
try{
  // Disconnect before final acceptance. A recording alone never grades.
  let a=await open('live-call-preparations')
  emit({...base,type:'vad',phase:'start'})
  await until(()=>events.some(e=>e.type==='course.v2.start'))
  await delay(50)
  await close(a.ws)
  const before=await control('snapshot')
  a=await open('live-call-preparations')
  // Switch off and back on while retaining the same authorized Voice socket.
  await control('A')
  const silent=synth
  await delay(100)
  assert.equal(synth,silent)
  emit({...base,type:'vad',phase:'start'})
  emit({...base,type:'endpoint',text:'Can I have tea, please?',reason:'smart_turn'})
  await until(()=>a.outputs.some(x=>x.type==='course.v2.final'))
  const decision=a.outputs.find(x=>x.type==='course.v2.final').decision
  assert.equal(decision.status,'accepted',JSON.stringify({intent:decision.intent,textLength:decision.text?.length,events:events.filter(e=>e.type==='course.v2.final').map(e=>({author:e.author,end:e.end}))}))
  assert.ok(decision.operationId)
  await close(a.ws)
  await control('tick')
  const accepted=await control('snapshot')
  assert.equal(accepted.operations,before.operations+1)
  // Recover with the legacy call endpoint while all acceleration flags are off.
  a=await open('live-calls')
  const restoredBase=await control('snapshot')
  const count=synth
  await delay(100)
  assert.equal(synth,count)
  // One explicit speak on the restored live connection, same local profile.
  const requestId='explicit-replay'
  a.ws.send(JSON.stringify({type:'course.v2.speak',requestId,deliveryId:a.grant.deliveryId,
                            contentRev:a.grant.contentRev,voice:'auto'}))
  await until(()=>a.outputs.some(x=>x.type==='course.v2.audio'))
  const acknowledged=new Set<number>()
  for(let i=0;i<2000;i++){
    for(const frame of a.outputs.filter(x=>x.type==='course.v2.audio')){
      if(acknowledged.has(frame.segment))continue
      acknowledged.add(frame.segment)
      a.ws.send(JSON.stringify({type:'course.v2.played',requestId,playbackId:frame.playbackId,
        segment:frame.segment,playedSamples:Buffer.from(frame.pcm,'base64').length/2}))
    }
    if(events.some(e=>e.type==='course.v2.playback'&&e.complete))break
    await delay(5)
  }
  await until(()=>events.some(e=>e.type==='course.v2.playback'&&e.complete))
  assert.ok(synth>count)
  await control('D')
  const reenabled=synth
  await delay(100)
  assert.equal(synth,reenabled)
  assert.equal(events.filter(e=>e.type==='course.v2.final').length,1)
  // Echo from the completed playback must be discarded, never graded.
  assert.ok(spoken)
  const finals=events.filter(e=>e.type==='course.v2.final').length
  emit({...base,type:'vad',phase:'start',utteranceId:2})
  emit({...base,type:'endpoint',text:spoken,reason:'smart_turn',utteranceId:2})
  await until(()=>events.filter(e=>e.type==='course.v2.final').length>finals)
  const echo=events.filter(e=>e.type==='course.v2.final').at(-1)
  assert.equal(echo.author,'echo')
  await close(a.ws)
  const restored=await control('snapshot')
  assert.equal(restored.operations,restoredBase.operations)
  assert.equal(restored.verdicts,accepted.verdicts)
  assert.equal(restored.verdicts,before.verdicts+1)
}finally{server.close()}
