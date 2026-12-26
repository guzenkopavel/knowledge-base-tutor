import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir,homedir} from 'node:os'
import {join} from 'node:path'
import {randomUUID} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {loadRuntime,exercise} from './runtime.mjs'

// The injected transport is the only permitted provider transport.
globalThis.fetch=async()=>{throw Error('External fetch disabled in fixture')}
const root=fileURLToPath(new URL('../../',import.meta.url))
const baseline=join(homedir(),'.local/share/persea-tts-pilot/ll5/baseline-parity')
for(const [arm,profiles] of [['D',['G','F']],['D',['X','X']],['D',['G','X']],
                             ['D',['L']],['A',['G','G']]]){
  test('controlled '+arm+' '+profiles.join('/'),{timeout:30000},async()=>{
    const runtime=await loadRuntime(arm==='A'?baseline:root)
    const dir=await mkdtemp(join(tmpdir(),'course-load-test-'))
    const run=randomUUID(), slots=Array.from({length:profiles.length===2?3:1},randomUUID)
    const calls=profiles.map(()=>randomUUID()), sends=[]
    const policy=(tariff,perRequest)=>({tariff,perRequest,requests:100,microUsd:10000000,maxBytes:65536})
    const cfg={run,total:10000000,requests:100,googleRoute:'google-vertex/global',
      fishVoice:'c35aeeb5f9c145199fbffdbc2ef8ed95',
      profiles:{G:policy('google',120000),F:policy('fish',0),X:policy('dec24-xai-15',15360)}}
    const ledger=new runtime.PilotLedger(join(dir,'cost.sqlite'),cfg.total,cfg.requests)
    let releaseFirst
    const fake=async(target,init)=>{
      assert.ok(target==='https://api.x.ai/v1/tts'||target==='https://openrouter.ai/api/v1/audio/speech')
      const body=JSON.parse(init.body), text=body.input??body.text
      sends.push(text)
      const pcm=Buffer.alloc(24000*2*0.3)
      for(let i=0;i<pcm.length;i+=2)pcm.writeInt16LE(100+Array.from(text).reduce((a,c)=>a+c.codePointAt(0),0),i)
      const stream=new ReadableStream({start(c){
        let ended=false
        const finish=()=>{if(ended)return;ended=true;init.signal.removeEventListener('abort',abort);c.close()}
        const abort=()=>{if(ended)return;ended=true;c.error(Error('stopped'))}
        init.signal.addEventListener('abort',abort,{once:true})
        c.enqueue(pcm)
        if(text==='Tea, please.')releaseFirst=finish
        else if(text==='A room, please.'){releaseFirst?.();finish()}
        else finish()
      }})
      return new Response(stream,{headers:{'content-type':'audio/pcm;rate=24000'}})
    }
    const make=runtime.courseSpeech({...cfg,openrouter:'fixture',xai:'fixture'},ledger,fake)
    const owner={create:(profile,slot)=>{
      let ordinal=0
      return make(profile,randomUUID(),()=>({run,slot,ordinal:ordinal++}))
    },close:async()=>ledger.close()}
    const row={index:0,arm,profiles,slots,calls,cancel:profiles.length===2&&
      ((profiles[0]==='X')===(profiles[1]==='X'))}
    try{
      const result=await exercise(runtime,row,owner,{localSynth:async()=>Buffer.alloc(7200,3),timeout:5000})
      assert.equal(result.status,'pass',JSON.stringify(result))
      if(row.cancel){
        assert.equal(result.metrics[1].denied,1)
        assert.equal(result.metrics[1].audioPackets,0)
        assert.equal(sends.length,2)
      }else assert.equal(sends.length,profiles[0]==='L'?0:profiles.length===2?3:1)
      assert.ok(result.metrics.every(m=>m.foreign===0&&m.late===0))
    }finally{await rm(dir,{recursive:true,force:true})}
  })
}
