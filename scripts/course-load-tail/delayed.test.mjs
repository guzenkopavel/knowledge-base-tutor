import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,mkdir,writeFile,rm,realpath} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {randomUUID} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {WebSocket} from 'ws'
import {loadRuntime,exercise} from '../course-load/runtime.mjs'
import {observeSockets,observeQuota} from './observe.mjs'

// Delay real frames at the application boundary. This is a controlled
// transport experiment, not evidence of the cause of the historical failure.
function delayFrames(mode){
  const proto=WebSocket.prototype, emit=proto.emit
  let first, packets=0, held=[], serverStop, ack=false, released=0
  const decode=raw=>{try{return JSON.parse(raw.toString())}catch{return {}}}
  const flush=()=>{
    const batch=held;held=[]
    for(const [socket,args] of batch){released++;emit.call(socket,'message',...args)}
  }
  proto.emit=function(name,...args){
    if(name!=='message')return emit.call(this,name,...args)
    const e=decode(args[0])
    if(!this._isServer && e.type==='course.v2.audio'){
      first??=e.requestId
      if(e.requestId===first && ++packets>1 && mode!=='normal'){
        if(!serverStop&&!ack){held.push([this,args]);return true}
        released++
      }
    }
    if(this._isServer && e.type==='course.v2.stop' && e.requestId===first){
      serverStop=true
      if(mode==='before')flush()
      const result=emit.call(this,name,...args)
      if(mode==='after-server')flush()
      return result
    }
    if(!this._isServer&&e.type==='course.v2.interrupted'&&e.requestId===first){
      ack=true
      const result=emit.call(this,name,...args)
      if(mode==='after-ack')flush()
      return result
    }
    return emit.call(this,name,...args)
  }
  return {get released(){return released},restore(){proto.emit=emit;held=[]}}
}

for(const mode of ['normal','before','after-server','after-ack']){
  test('real X/X controlled stop '+mode,{timeout:30000},async()=>{
    const dir=await mkdtemp(join(await realpath(tmpdir()),'tail-stop-'))
    const saved={...process.env}, fetcher=globalThis.fetch
    let observer, transport, restoreQuota
    try{
      const registry=join(dir,'registry')
      await mkdir(registry,{mode:0o700})
      process.env.TMPDIR=registry
      const credential=join(dir,'fixture.env')
      await writeFile(credential,'XAI_API_KEY=fixture\n',{mode:0o600})
      process.env.COURSES_TTS_CREDENTIALS=credential
      process.env.COURSES_TTS_XAI_KEYCHAIN='0'
      const policy={tariff:'dec24-xai-15',perRequest:15360,requests:10,microUsd:153600,maxBytes:1024}
      await writeFile(join(dir,'pilot.json'),JSON.stringify({run:randomUUID(),total:10000000,requests:10,
        googleRoute:'google-vertex/global',profiles:{X:policy}}),{mode:0o600})
      let calls=0
      globalThis.fetch=async(target,init)=>{
        assert.equal(target,'https://api.x.ai/v1/tts')
        const data=Buffer.alloc(24000,++calls)
        return new Response(data,{headers:{'content-type':'audio/pcm;rate=24000'}})
      }
      observer=observeSockets()
      transport=delayFrames(mode)
      const root=fileURLToPath(new URL('../../',import.meta.url))
      const runtime=await loadRuntime(root)
      restoreQuota=observeQuota(runtime.sharedTtsBudget,observer.diagnostics)
      const owner=await runtime.pilotOwner(dir,'api')
      const result=await exercise(runtime,{index:16,arm:'A',profiles:['X','X'],attempts:['X','X','X'],
        slots:Array.from({length:3},randomUUID),calls:Array.from({length:2},randomUUID),cancel:true},
        owner,{timeout:5000})
      const d=observer.diagnostics
      assert.equal(d.localStops,2,JSON.stringify({result,d}))
      assert.equal(d.serverStops,2,JSON.stringify({result,d}))
      assert.ok(d.acknowledged>=1,JSON.stringify({result,d}))
      assert.equal(d.deniedAbort,1,JSON.stringify({result,d}))
      assert.equal(d.deniedTimeout+d.deniedOther,0)
      assert.equal(result.metrics[1].dispatched,0)
      assert.equal(result.metrics[1].denied,1)
      assert.equal(result.metrics[0].released,1)
      assert.equal(result.metrics[2].complete,true)
      if(mode==='normal'){
        assert.equal(result.status,'pass',JSON.stringify(result))
        assert.equal(d.lateBeforeServer+d.lateAfterServer+d.lateAfterAck,0)
      }else{
        assert.ok(transport.released>0,JSON.stringify({result,d}))
        // The legacy runtime reports pass here. The protocol validator rejects
        // it on the late counter, and tail.py retains it as unproven.
        assert.equal(result.status,'pass',JSON.stringify(result))
        assert.ok(result.metrics[0].late>0)
        const key={before:'lateBeforeServer','after-server':'lateAfterServer','after-ack':'lateAfterAck'}[mode]
        assert.ok(d[key]>0,JSON.stringify({result,d}))
      }
    }finally{
      restoreQuota?.();transport?.restore();observer?.restore();globalThis.fetch=fetcher
      for(const k of Object.keys(process.env))if(!(k in saved))delete process.env[k]
      Object.assign(process.env,saved)
      await rm(dir,{recursive:true,force:true})
    }
  })
}
