// Isolated browser scope checks. No browser, socket or database is started.
import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, realpathSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { qualityCampaign, verifyLatencyFixture } from '../../apps/courses-web/tests/live-fixtures.ts'
import { latencyEndpoint } from '../../apps/courses-web/tests/live-latency.ts'

const subject='00000000-0000-4000-8000-000000000001'
function scope(arm, tail) {
  const name=tail?'quality2':'quality1'
  return {COURSES_QUALITY_APPROVED:'1',COURSES_DIALOGUE_CAMPAIGN:name+'-'+arm,
    ...(tail?{COURSES_QUALITY_TAIL:'1'}:{})}
}

test('both arms require the exact campaign and explicit tail selector',()=>{
  for (const arm of ['A','D']) for (const tail of [false,true])
    assert.equal(qualityCampaign(arm,scope(arm,tail)),tail?'quality2':'quality1')
  assert.equal(qualityCampaign('A',{COURSES_QUALITY_APPROVED:'1'}),'quality1')
  assert.throws(()=>qualityCampaign('D',{COURSES_QUALITY_APPROVED:'1',COURSES_QUALITY_TAIL:'1'}))
  for (const [arm,env] of [
    ['A',{...scope('A',false),COURSES_QUALITY_TAIL:'1'}],
    ['D',{...scope('D',true),COURSES_QUALITY_TAIL:'0'}],
    ['A',{...scope('A',true),COURSES_DIALOGUE_CAMPAIGN:'quality2-D'}],
    ['D',{...scope('D',true),COURSES_QUALITY_APPROVED:'0'}],
    ['A',{...scope('A',true),COURSES_MATRIX_APPROVED:'1'}],
    ['B',scope('B',true)]
  ]) assert.throws(()=>qualityCampaign(arm,env))
})

test('actual fixture and endpoint select the matching A/D directory without I/O outside temp HOME',()=>{
  const root=realpathSync(mkdtempSync(join(tmpdir(),'quality-tail-scope-')))
  const old={...process.env}
  try {
    for (const key of Object.keys(process.env)) delete process.env[key]
    for (const arm of ['A','D']) for (const tail of [false,true]) {
      for (const key of Object.keys(process.env)) delete process.env[key]
      const base=join(root,'.local/share/persea-tts-pilot/ll5',tail?'quality2':'quality1')
      const mem=join(base,'memory')
      mkdirSync(mem,{recursive:true})
      const file=join(mem,arm==='A'?'client-A.json':'client.json')
      const memory=arm==='A'?'19742':'19942'
      writeFileSync(file,JSON.stringify({a:{tenant:'demo',memory:'http://127.0.0.1:'+memory,
        agent:'http://127.0.0.1:19944',operator:'http://127.0.0.1:19945'}}))
      const prefix=arm==='A'?'197':'199'
      Object.assign(process.env,{HOME:root,...scope(arm,tail),LATENCY_ARM:arm,LIVE_VERSION:arm==='A'?'base':'candidate',
        COURSES_TTS_DIRECTORY:base,COURSES_COMPANION_CONFIG:file,COURSES_TTS_ISOLATED:'1',
        COURSES_MV_TEST:'1',COURSES_TTS_COMPARE:'1',COURSES_LATENCY_DIAG:'1',
        COURSES_DIAGNOSTIC_APPROVED:'1',COURSES_ORIGIN:'http://127.0.0.1:'+prefix+'50',
        COURSES_DSN:'postgresql://companion_courses:fixture@127.0.0.1:'+prefix+'49/companion_courses'})
      verifyLatencyFixture(subject)
      assert.equal(latencyEndpoint()?.arm,arm)
      process.env.COURSES_DIALOGUE_CAMPAIGN=(tail?'quality1':'quality2')+'-'+arm
      assert.throws(()=>verifyLatencyFixture(subject))
      process.env.COURSES_DIALOGUE_CAMPAIGN=(tail?'quality2':'quality1')+'-'+arm
      process.env.COURSES_TTS_DIRECTORY=base+'-other'
      assert.throws(()=>verifyLatencyFixture(subject))
    }
  } finally {
    for (const key of Object.keys(process.env)) delete process.env[key]
    Object.assign(process.env,old)
    rmSync(root,{recursive:true,force:true})
  }
})
