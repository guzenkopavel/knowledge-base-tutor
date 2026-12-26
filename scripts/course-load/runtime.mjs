// Synthetic platform exercise over the actual Voice server and provider adapters.
// Network transport is injected only by the offline test entry point.
import {AsyncLocalStorage} from 'node:async_hooks'
import {createHash, randomUUID} from 'node:crypto'
import {once} from 'node:events'
import {setTimeout as delay} from 'node:timers/promises'
import {pathToFileURL} from 'node:url'
import {join} from 'node:path'
import {WebSocket} from 'ws'

const TEXT=['Tea, please.','A room, please.','Thank you.']
const now=()=>performance.now()
const empty=()=>({admitted:0,denied:0,waiting:0,released:0,dispatched:0,firstMs:null,waitMs:null,
  audioPackets:0,complete:false,stopped:false,late:0,foreign:0})
const url=(root,file)=>pathToFileURL(join(root,'services/voice-api/src',file)).href
const assert=(condition,message)=>{if(!condition)throw Error(message)}
async function until(test,ms=5000){
  const end=now()+ms
  while(!test()){if(now()>=end)return false;await delay(2)}
  return true
}
export async function loadRuntime(root){
  const [{courseServer},{PilotCalls,pilotOwner},{sharedTtsBudget,quotaGroup},
    {courseSpeech},{PilotLedger}]=await Promise.all([
    import(url(root,'course-call.ts')),import(url(root,'providers/course-pilot.ts')),
    import(url(root,'providers/tts-budget.ts')),import(url(root,'providers/course-speech.ts')),
    import(url(root,'providers/pilot-ledger.ts'))])
  return {courseServer,PilotCalls,pilotOwner,sharedTtsBudget,quotaGroup,courseSpeech,PilotLedger}
}

// owner must come from pilotOwner in production, or from the isolated test factory.
export async function exercise(runtime,row,owner,{localSynth,timeout=35000}={}){
  const {courseServer,PilotCalls,sharedTtsBudget,quotaGroup,PilotLedger}=runtime
  const metrics=row.slots.map(empty), context=new AsyncLocalStorage()
  const active=new Map(), ids=new Map(), clients=[], hashes=new Map(), held=new Set(), waiting=new Set()
  const groups={G:quotaGroup('https://openrouter.ai'),F:quotaGroup('https://openrouter.ai'),
    X:quotaGroup('https://api.x.ai')}
  const state=p=>p==='L'?{running:0,queued:0}:sharedTtsBudget.state(groups[p])
  const original=sharedTtsBudget.acquire
  const acquire=original.bind(sharedTtsBudget)
  let bad=false, proofMissing=false, server, overlapped=null, onFirstDispatch
  // Observe the real ledger transition without granting permission or holding a lease.
  const reserve=PilotLedger.prototype.reserve
  PilotLedger.prototype.reserve=function(key,...args){
    const ticket=reserve.call(this,key,...args), i=row.slots.indexOf(key.slot)
    if(i<0){bad=true;throw Error('Unregistered ledger slot')}
    return {...ticket,dispatch(){
      const value=ticket.dispatch()
      metrics[i].dispatched++
      if(i===0&&onFirstDispatch){try{onFirstDispatch()}catch{bad=true}}
      return value
    }}
  }
  sharedTtsBudget.acquire=async request=>{
    const slot=context.getStore(), i=row.slots.indexOf(slot), start=now()
    if(i<0){bad=true;throw Error('Unregistered synthesis')}
    const m=metrics[i]
    try{
      const pending=acquire(request)
      if(i===1&&state(row.profiles[1]).queued>0){m.waiting=1;waiting.add(i)}
      const lease=await pending
      waiting.delete(i)
      m.admitted++;m.waitMs=Math.round(now()-start);held.add(i)
      if(i===1&&held.has(0))overlapped=true
      let released=false
      return {...lease,release(){if(!released){released=true;held.delete(i);m.released++;lease.release()}}}
    }catch(error){waiting.delete(i);m.denied++;m.waitMs=Math.round(now()-start);throw error}
  }
  const pilot=new PilotCalls((profile,slot)=>{
    const stream=owner.create(profile,slot)
    return phrase=>context.run(slot,()=>stream(phrase))
  })
  const origin='http://127.0.0.1:18650'
  const ingress=async(event,signal,external)=>{
    signal.throwIfAborted()
    const entry=ids.get(event.callId)
    if(!entry||entry.closed)throw Error('Unknown call')
    if(event.type==='course.v2.open'){
      if(entry.opened||event.ticket!==entry.ticket)throw Error('Invalid synthetic ticket')
      entry.opened=true
      return {status:'accepted',scopeRev:entry.scope,generation:1,deliveryId:entry.delivery}
    }
    if(!entry.opened||event.scopeRev!==entry.scope||event.generation!==1||event.deliveryId!==entry.delivery)
      throw Error('Scope mismatch')
    if(event.type==='course.v2.closed'){entry.closed=true;return {status:'accepted'}}
    if(event.type==='course.v2.lease')
      return {status:'accepted',scopeRev:entry.scope,generation:1,deliveryId:entry.delivery}
    const attempt=active.get(event.requestId)
    if(!attempt||attempt.callId!==event.callId||event.contentRev!==attempt.rev||
       !Number.isSafeInteger(event.seq)||event.seq<1||attempt.seen.has(event.seq)||
       (event.type==='course.v2.speak'&&event.seq<=attempt.seq))
      throw Error('Request mismatch')
    // Cursor writes may arrive after a later authorization read. The server
    // permits this ordering while rejecting repeated events and stale speaks.
    attempt.seen.add(event.seq)
    attempt.seq=Math.max(attempt.seq,event.seq)
    if(event.type==='course.v2.speak'){
      if(external!==(attempt.profile!=='L'))throw Error('External scope mismatch')
      return {status:'accepted',text:attempt.text,contentRev:attempt.rev,protected:true,
        ...(external?{externalTts:{version:1,allowed:true,purpose:'personal'}}:{})}
    }
    if(event.type==='course.v2.playback'){
      if(attempt.playback!==event.playbackId)throw Error('Foreign cursor')
      if(event.complete)metrics[attempt.i].complete=true
    }
    return {status:'accepted'}
  }
  const send=(c,obj)=>{if(c.ws.readyState===WebSocket.OPEN)c.ws.send(JSON.stringify(obj))}
  const request=(c,i,slot,profile,text)=>{
    const requestId=randomUUID(),rev=randomUUID()
    const a={i,slot,profile,text,rev,callId:c.id,started:now(),playback:undefined,stopped:false,seen:new Set(),seq:0}
    active.set(requestId,a);c.requests.push(requestId)
    send(c,{type:'course.v2.speak',requestId,deliveryId:c.delivery,contentRev:rev,voice:'en'})
    return requestId
  }
  const stop=(c,id)=>{
    const a=active.get(id);if(!a)return
    a.stopped=true;metrics[a.i].stopped=true
    send(c,{type:'course.v2.stop',requestId:id})
  }
  try{
    server=courseServer({port:0,origin,pilot,inputUrl:'',inputToken:'',
      ingress:async()=>{throw Error('v1 disabled')},liveIngress:ingress,
      connect:async()=>({version:2,sendAudio(){},mute(){},close(){}}),
      ...(localSynth?{liveSynth:localSynth}:{})})
    await once(server,'listening')
    const address=server.address()
    assert(address&&typeof address!=='string','No listener')
    for(const id of row.calls){
      const c={id,scope:randomUUID(),delivery:randomUUID(),ticket:randomUUID(),requests:[],ready:false,opened:false,closed:false,
        ws:new WebSocket('ws://127.0.0.1:'+address.port+'/course.v2',{origin})}
      ids.set(id,c);clients.push(c)
      c.ws.on('error',()=>{bad=true})
      c.ws.on('message',raw=>{
        try{
          const e=JSON.parse(raw.toString())
          if(e.type==='course.v2.ready'){assert(e.callId===id,'Foreign ready');c.ready=true;return}
          const a=active.get(e.requestId)
          if(!a||a.callId!==id){bad=true;return}
          const m=metrics[a.i]
          if(a.stopped&&e.type==='course.v2.audio'){m.late++;return}
          if(e.type==='course.v2.speaking'){
            assert(!a.playback,'Duplicate playback');a.playback=e.playbackId
          }else if(e.type==='course.v2.audio'){
            assert(a.playback===e.playbackId,'Foreign playback')
            const bytes=Buffer.from(e.pcm,'base64')
            assert(bytes.length>0&&bytes.length%2===0,'Invalid PCM')
            m.audioPackets++;m.firstMs??=Math.round(now()-a.started)
            // Compare only nonzero packets across calls. A match is ambiguous
            // evidence, so fail closed; no audio or hashes leave the process.
            if(bytes.some(b=>b!==0)){
              const h=createHash('sha256').update(bytes).digest('hex')
              const prior=hashes.get(h)
              if(prior&&prior!==id){m.foreign++;bad=true}
              hashes.set(h,id)
            }
            // Advance a real-time simulated player, in order, only after the
            // corresponding PCM duration. No fabricated immediate cursor.
            c.play=(c.play??Promise.resolve()).then(async()=>{
              await delay(Math.ceil(bytes.length*500/e.sampleRate))
              if(!a.stopped&&!c.closed)send(c,{type:'course.v2.played',requestId:e.requestId,
                playbackId:e.playbackId,segment:e.segment,playedSamples:bytes.length/2})
            }).catch(()=>{bad=true})
          }else if(e.type==='course.v2.error'&&!a.stopped){bad=true}
        }catch{bad=true}
      })
      await once(c.ws,'open');send(c,{type:'course.v2.open',callId:id,ticket:c.ticket})
    }
    if(!await until(()=>clients.every(c=>c.ready)))return {index:row.index,arm:row.arm,status:'unproven',metrics,overlap:overlapped}
    for(let i=0;i<clients.length;i++)pilot.select({callId:clients[i].id,profile:row.profiles[i],
      revision:0,slot:row.slots[i]})
    let second
    if(clients.length===2)onFirstDispatch=()=>{
      second=request(clients[1],1,row.slots[1],row.profiles[1],TEXT[1])
    }
    const first=request(clients[0],0,row.slots[0],row.profiles[0],TEXT[0])
    if(clients.length===1){
      if(!await until(()=>metrics[0].complete||bad,timeout))bad=true
    }else{
      // Start the second call at real dispatch, without holding a quota lease.
      // Buffered responses can finish before its admission; that is unproven.
      if(!await until(()=>second!==undefined||bad||metrics[0].complete,timeout)||!second)bad=true
      const p1=row.profiles[1]
      if(row.cancel&&!bad){
        const ready=await until(()=>waiting.has(1)&&held.has(0)&&metrics[0].audioPackets>0||
          metrics[0].complete||bad,timeout)
        if(ready&&waiting.has(1)&&held.has(0)&&metrics[0].audioPackets&&!metrics[0].complete){
          overlapped=true
          stop(clients[1],second)
          await until(()=>!waiting.has(1)&&metrics[1].denied===1,3000)
          stop(clients[0],first)
          if(!await until(()=>metrics[0].released===1&&metrics[1].denied===1,5000))bad=true
        }else{
          proofMissing=true
          if(second&&!metrics[1].complete)stop(clients[1],second)
          if(!metrics[0].complete)stop(clients[0],first)
        }
      }else if(!bad){
        if(!await until(()=>overlapped===true||bad||metrics[0].complete&&metrics[1].complete,timeout)
           ||overlapped!==true)proofMissing=true
        if(!await until(()=>metrics[0].complete&&metrics[1].complete||bad,timeout))bad=true
      }
      if(!await until(()=>Object.keys(groups).every(p=>state(p).running===0&&state(p).queued===0),5000))bad=true
      if(!bad){
        pilot.select({callId:clients[1].id,profile:p1,revision:1,slot:row.slots[2]})
        request(clients[1],2,row.slots[2],p1,TEXT[2])
        if(!await until(()=>metrics[2].complete||bad,timeout))bad=true
      }
    }
    // A late packet after stop must be detected before closing the sockets.
    await delay(150)
    if(!await until(()=>Object.keys(groups).every(p=>state(p).running===0&&state(p).queued===0),5000))bad=true
    const status=bad||proofMissing?'unproven':'pass'
    return {index:row.index,arm:row.arm,status,metrics,overlap:overlapped}
  }catch{
    return {index:row.index,arm:row.arm,status:'unproven',metrics,overlap:overlapped}
  }finally{
    for(const c of clients){c.closed=true;c.ws.terminate()}
    if(server)await new Promise(resolve=>server.close(()=>resolve()))
    const drained=await until(()=>Object.keys(groups).every(p=>state(p).running===0&&state(p).queued===0),5000)
    sharedTtsBudget.acquire=original
    PilotLedger.prototype.reserve=reserve
    await owner.close()
    if(!drained)throw Error('Owned quota did not drain')
  }
}
