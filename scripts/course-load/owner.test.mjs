import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,mkdir,writeFile,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {randomUUID} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {DatabaseSync} from 'node:sqlite'
import {loadRuntime,exercise} from './runtime.mjs'

test('real pilotOwner with isolated ledger and injected provider',{timeout:30000},async()=>{
  const dir=await mkdtemp(join(tmpdir(),'course-load-owner-'))
  const saved={...process.env}, originalFetch=globalThis.fetch
  try{
    const registry=join(dir,'registry')
    await mkdir(registry,{mode:0o700})
    // The owner registry uses os.tmpdir() at module import time.
    process.env.TMPDIR=registry
    const credential=join(dir,'fixture.env')
    await writeFile(credential,'OPENROUTER_API_KEY=fixture\nXAI_API_KEY=fixture\n',{mode:0o600})
    process.env.COURSES_TTS_CREDENTIALS=credential
    process.env.COURSES_TTS_XAI_KEYCHAIN='0'
    const run=randomUUID(), slot=randomUUID(), call=randomUUID()
    const policy=(tariff,perRequest)=>({tariff,perRequest,requests:10,microUsd:1000000,maxBytes:65536})
    const config={run,total:10000000,requests:10,googleRoute:'google-vertex/global',
      profiles:{G:policy('google',120000)}}
    await writeFile(join(dir,'pilot.json'),JSON.stringify(config),{mode:0o600})
    let sends=0
    globalThis.fetch=async(target,init)=>{
      assert.equal(target,'https://openrouter.ai/api/v1/audio/speech')
      assert.equal(JSON.parse(init.body).model,'google/gemini-3.8-flash-lite-tts')
      sends++
      const pcm=Buffer.alloc(14400,4)
      return new Response(pcm,{headers:{'content-type':'audio/pcm;rate=24000'}})
    }
    const root=fileURLToPath(new URL('../../',import.meta.url))
    const runtime=await loadRuntime(root)
    const owner=await runtime.pilotOwner(dir,'api')
    const result=await exercise(runtime,{index:0,arm:'D',profiles:['G'],attempts:['G'],
      slots:[slot],calls:[call],cancel:false},owner,{timeout:5000})
    assert.equal(result.status,'pass',JSON.stringify(result))
    assert.equal(sends,1)
    const db=new DatabaseSync(join(dir,'cost.sqlite'),{readOnly:true})
    try{
      const rows=db.prepare('SELECT run,slot,ordinal,route,state,status FROM dispatch').all()
      assert.equal(rows.length,1)
      assert.deepEqual({...rows[0]},{run,slot,ordinal:0,route:'G',state:'unknown',status:200})
    }finally{db.close()}
  }finally{
    globalThis.fetch=originalFetch
    for(const k of Object.keys(process.env))if(!(k in saved))delete process.env[k]
    Object.assign(process.env,saved)
    await rm(dir,{recursive:true,force:true})
  }
})


for(const profiles of [['G','F'],['L']]){
  test('buffered real owner '+profiles.join('/'),{timeout:30000},async()=>{
    const dir=await mkdtemp(join(tmpdir(),'course-load-buffered-'))
    const saved={...process.env}, originalFetch=globalThis.fetch
    try{
      const registry=join(dir,'registry')
      await mkdir(registry,{mode:0o700})
      process.env.TMPDIR=registry
      const credential=join(dir,'fixture.env')
      await writeFile(credential,'OPENROUTER_API_KEY=fixture\n',{mode:0o600})
      process.env.COURSES_TTS_CREDENTIALS=credential
      process.env.COURSES_TTS_XAI_KEYCHAIN='0'
      const run=randomUUID(), slots=Array.from({length:profiles.length===2?3:1},randomUUID)
      const policy=(tariff,perRequest)=>({tariff,perRequest,requests:10,microUsd:1000000,maxBytes:65536})
      const config={run,total:10000000,requests:10,googleRoute:'google-vertex/global',
        profiles:profiles[0]==='L'?{}:{G:policy('google',120000),F:policy('fish',0)}}
      if(profiles[0]!=='L')config.fishVoice='c35aeeb5f9c145199fbffdbc2ef8ed95'
      await writeFile(join(dir,'pilot.json'),JSON.stringify(config),{mode:0o600})
      let sends=0
      globalThis.fetch=async(target,init)=>{
        assert.equal(target,'https://openrouter.ai/api/v1/audio/speech')
        sends++
        const input=JSON.parse(init.body).input
        const pcm=Buffer.alloc(14400)
        for(let i=0;i<pcm.length;i+=2)pcm.writeInt16LE(100+input.length,i)
        // Entire response is immediately available, with no artificial quota hold.
        return new Response(pcm,{headers:{'content-type':'audio/pcm;rate=24000'}})
      }
      const root=fileURLToPath(new URL('../../',import.meta.url))
      const runtime=await loadRuntime(root), owner=await runtime.pilotOwner(dir,'api')
      const result=await exercise(runtime,{index:0,arm:'D',profiles,attempts:profiles.length===2?[...profiles,'F']:profiles,
        slots,calls:profiles.map(()=>randomUUID()),cancel:false},owner,{localSynth:async()=>Buffer.alloc(7200,3),timeout:5000})
      if(profiles[0]==='L'){
        assert.equal(result.status,'pass',JSON.stringify(result))
        assert.equal(sends,0)
      }else{
        assert.equal(sends,3,JSON.stringify(result))
        assert.equal(result.metrics[2].complete,true)
        assert.equal(result.metrics[2].dispatched,1)
        if(result.overlap!==true)assert.equal(result.status,'unproven')
        if(result.status==='pass')assert.equal(result.overlap,true)
      }
    }finally{
      globalThis.fetch=originalFetch
      for(const k of Object.keys(process.env))if(!(k in saved))delete process.env[k]
      Object.assign(process.env,saved)
      await rm(dir,{recursive:true,force:true})
    }
  })
}
