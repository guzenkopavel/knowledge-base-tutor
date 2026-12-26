import test from 'node:test'
import assert from 'node:assert/strict'
import { feedbackCase, feedbackEvidence, interruptMetrics, reference, summarize, type Trace } from './live-timing.ts'

function fixture(manual: boolean) {
  const pcm = new Int16Array(48000)
  pcm.fill(300, 0, 480)
  pcm.fill(1000, 960, 1201)
  const wav = reference(pcm)
  const trace: Trace = {
    capture: [...wav.bins.map(n => n * .8), 0], anchors: [10], gaps: [],
    manual, complete: true,
    marks: {
      ...(manual ? { review: 80, submit: 120 } : {}),
      receipt: 150, verdict: 200, screen: 220, sound: 400, content: 420, end: 900,
    },
  }
  return { trace, wav }
}

for (const hotel of [false, true]) for (const trial of ['success', 'error', 'help']) {
  test('same ' + (hotel ? 'hotel' : 'cafe') + ' ' + trial + ' stimulus in both modes', () => {
    const sample = feedbackCase(hotel, trial)
    assert.deepEqual(sample, feedbackCase(hotel, trial))
    assert.ok(sample.text.length > 0)
    if (trial === 'help') assert.deepEqual(sample.credit, [])
    if (trial === 'error') assert.deepEqual(sample.credit, hotel ? ['polite-request'] : [])
    if (trial === 'success') assert.deepEqual(sample.credit, hotel ? ['polite-request', 'quantity'] : ['polite-request'])
    for (const mode of ['review', 'auto']) {
      const { trace, wav } = fixture(mode === 'review')
      const result = summarize(trace, mode, wav)
      assert.equal(feedbackEvidence(trace, result, mode), 'ok')
      assert.equal(result.c1, mode === 'review' ? 45 : 115)
      assert.equal(result.c2, 220)
      assert.equal(result.c3, 50)
      assert.equal(result.fullWait, 385)
      // Delayed TTS never changes when the result becomes visible.
      trace.marks.sound = 10000
      trace.marks.content = 10020
      trace.marks.end = 11000
      const delayed = summarize(trace, mode, wav)
      assert.equal(delayed.toScreen, result.toScreen)
      assert.equal(feedbackEvidence(trace, delayed, mode), 'ok')
    }
  })
}

test('feedback rejects wrong submission mode, absent evidence, late or incomplete cursor', () => {
  const { trace, wav } = fixture(true)
  const check = (t: Trace, mode = 'review') => feedbackEvidence(t, summarize(t, mode, wav), mode)
  assert.equal(check(trace, 'auto'), 'lost')
  assert.equal(check({ ...trace, complete: false }), 'lost')
  assert.equal(check({ ...trace, mismatch: true }), 'error')
  assert.equal(check({ ...trace, interrupted: true }), 'cancelled')
  assert.equal(check({ ...trace, denied: true }), 'denied')
  assert.equal(check({ ...trace, marks: { ...trace.marks, content: 190 } }), 'lost')
  assert.equal(check({ ...trace, marks: { ...trace.marks, end: 410 } }), 'lost')
  assert.equal(check({ ...trace, marks: { ...trace.marks, screen: NaN } }), 'lost')
  assert.equal(check({ ...trace, capture: trace.capture.map(() => 0) }), 'lost')
})

test('C5 uses actual output stop and distinguishes early stop, missing evidence and button', () => {
  const trace: Trace = { capture: [], anchors: [], gaps: [], interrupted: true,
    marks: { sound: 100, interruptStart: 200, stopCall: 230, stopped: 270, detected: 300, listen: 250 } }
  assert.deepEqual(interruptMetrics(trace, 'voice'), {
    valid: true, c5: 0, signedStopDeltaMs: -30, detection: 100, endToStop: 70,
  })
  const button = { ...trace, marks: { ...trace.marks, detected: 210 } }
  assert.deepEqual(interruptMetrics(button, 'button'), {
    valid: true, c5: 60, signedStopDeltaMs: 60, detection: 10, endToStop: 70,
  })
  assert.equal(interruptMetrics({ ...trace, marks: { ...trace.marks, stopped: undefined as unknown as number } }, 'voice').valid, false)
  assert.equal(interruptMetrics({ ...trace, mismatch: true }, 'voice').valid, false)
  assert.equal(interruptMetrics(trace, 'button').valid, false)
  assert.equal(interruptMetrics({ ...trace, marks: { interruptStart: 200, detected: 300 } }, 'before').valid, true)
  assert.equal(interruptMetrics({ ...trace, marks: { interruptStart: 200, detected: 300, firstScheduled: 201 } }, 'before').valid, false)
  assert.equal(interruptMetrics({ ...trace, interrupted: false }, 'voice').valid, false)
})

import { installQualityCursor, normalized, qualityCorpus } from './latency-quality.ts'
test('quality corpus repeats fixed mixed, Russian and English inputs', () => {
  const corpus=qualityCorpus()
  assert.equal(corpus.length,14)
  assert.deepEqual(corpus.map(x=>x.id),['1','2'].flatMap(pass=>
    ['02','03','04','05','06','11','12'].map(id=>id+'-'+pass)))
  assert.deepEqual(corpus.slice(0,7).map(x=>x.text),corpus.slice(7).map(x=>x.text))
  assert.match(corpus.find(x=>x.id==='06-1')!.text,/two towel,/)
  assert.equal(normalized('  one\n two  '),'one two')
})

test('quality cursor requires complete separate replays and ignores stale packets', () => {
  class Socket extends EventTarget {
    send(_raw: string) {}
    receive(event: object) { this.dispatchEvent(new MessageEvent('message',{data:JSON.stringify(event)})) }
  }
  const previous=Object.getOwnPropertyDescriptor(globalThis,'window')
  const window={WebSocket:Socket,qualityCursor:{completed:0,invalid:false}}
  Object.defineProperty(globalThis,'window',{configurable:true,value:window})
  try {
    installQualityCursor()
    const socket=new window.WebSocket()
    const send=(e:object)=>socket.send(JSON.stringify(e))
    const audio=(requestId:string,playbackId:string,segment=0)=>
      socket.receive({type:'course.v2.audio',requestId,playbackId,segment,pcm:btoa('abcd')})
    const played=(requestId:string,playbackId:string)=>send({type:'course.v2.played',requestId,playbackId,segment:0,playedSamples:2})
    const end=(requestId:string,playbackId:string)=>socket.receive({type:'course.v2.audioEnd',requestId,playbackId})
    send({type:'course.v2.speak',requestId:'a'})
    audio('a','p'); end('a','p')
    assert.equal(window.qualityCursor.completed,0)
    played('a','p')
    assert.equal(window.qualityCursor.completed,1)
    send({type:'course.v2.speak',requestId:'b'})
    audio('a','p'); audio('b','q'); played('b','q'); end('b','q')
    assert.deepEqual(window.qualityCursor,{completed:2,invalid:false})
    send({type:'course.v2.speak',requestId:'c'})
    audio('c','r',1)
    assert.equal(window.qualityCursor.invalid,true)
  } finally {
    if(previous) Object.defineProperty(globalThis,'window',previous)
    else Reflect.deleteProperty(globalThis,'window')
  }
})

import { qualityEndpoint } from './latency-quality.ts'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { once } from 'node:events'
test('quality guard accepts active A/D only with separate local meter', async () => {
  const home=mkdtempSync('/tmp/q-')
  const dir=home+'/.local/share/persea-tts-pilot/ll5/quality1'
  mkdirSync(dir,{recursive:true,mode:0o700})
  const server=createServer()
  server.listen(dir+'/control.sock')
  await once(server,'listening')
  const keys=['HOME','LATENCY_ARM','LIVE_VERSION','COURSES_TTS_ISOLATED','COURSES_TTS_PILOT',
    'COURSES_MV_TEST','COURSES_QUALITY_APPROVED','COURSES_TTS_DIRECTORY','COURSES_ORIGIN','COURSES_DSN','COURSES_ENGINE']
  const old=Object.fromEntries(keys.map(k=>[k,process.env[k]]))
  try {
    Object.assign(process.env,{HOME:home,COURSES_TTS_ISOLATED:'1',COURSES_TTS_PILOT:'synthetic',
      COURSES_MV_TEST:'1',COURSES_QUALITY_APPROVED:'1',COURSES_TTS_DIRECTORY:dir,COURSES_ENGINE:'reference'})
    for (const [arm,prefix,version] of [['A','197','base'],['D','199','candidate']]) {
      Object.assign(process.env,{LATENCY_ARM:arm,LIVE_VERSION:version,
        COURSES_ORIGIN:'http://127.0.0.1:'+prefix+'50',
        COURSES_DSN:'postgresql://test@127.0.0.1:'+prefix+'49/companion_courses'})
      assert.equal(qualityEndpoint().arm,arm)
      const origin=process.env.COURSES_ORIGIN!
      process.env.COURSES_ORIGIN='http://127.0.0.1:18850'
      assert.throws(qualityEndpoint)
      process.env.COURSES_ORIGIN=origin
      process.env.COURSES_TTS_DIRECTORY=dir.replace('quality1','block1')
      assert.throws(qualityEndpoint)
      process.env.COURSES_TTS_DIRECTORY=dir
    }
  } finally {
    for (const [key,value] of Object.entries(old)) {
      if(value===undefined) delete process.env[key]
      else process.env[key]=value
    }
    server.close()
    rmSync(home,{recursive:true,force:true})
  }
})

import { learner, verifyLatencyFixture } from './live-fixtures.ts'
import { realpathSync, writeFileSync } from 'node:fs'
test('quality learner binds each registered subject before any external execution', () => {
  const home=realpathSync(mkdtempSync('/tmp/q-'))
  const base=home+'/.local/share/persea-tts-pilot/ll5/quality1'
  mkdirSync(base+'/memory',{recursive:true,mode:0o700})
  const keys=['HOME','LATENCY_ARM','COURSES_TTS_ISOLATED','COURSES_QUALITY_APPROVED',
    'COURSES_TTS_DIRECTORY','COURSES_COMPANION_CONFIG','PILOT_NEW_SUBJECT']
  const old=Object.fromEntries(keys.map(k=>[k,process.env[k]]))
  const subjects=['11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222']
  try {
    for(const [arm,port,file] of [['A','19742','client-A.json'],['D','19942','client.json']]) {
      const config=base+'/memory/'+file
      writeFileSync(config,JSON.stringify({a:{tenant:'demo',memory:'http://127.0.0.1:'+port,
        agent:'http://127.0.0.1:19944',operator:'http://127.0.0.1:19945'}}))
      Object.assign(process.env,{HOME:home,LATENCY_ARM:arm,COURSES_TTS_ISOLATED:'1',
        COURSES_QUALITY_APPROVED:'1',COURSES_TTS_DIRECTORY:base,COURSES_COMPANION_CONFIG:config})
      const calls:string[]=[]
      for(const subject of subjects) {
        verifyLatencyFixture(subject)
        const token=learner([],subject,(_file,_args,options)=>{
          calls.push(options.env.PILOT_NEW_SUBJECT!)
          return 'fixture'
        })
        assert.equal(token,'fixture')
      }
      assert.deepEqual(calls,subjects)
      let executed=false
      assert.throws(()=>learner([],'invalid',()=>{executed=true;return 'fixture'}))
      assert.equal(executed,false)
      process.env.COURSES_COMPANION_CONFIG=base+'/memory/wrong.json'
      assert.throws(()=>learner([],subjects[0],()=>{executed=true;return 'fixture'}))
      assert.equal(executed,false)
    }
  } finally {
    for(const [key,value] of Object.entries(old)) {
      if(value===undefined) delete process.env[key]
      else process.env[key]=value
    }
    rmSync(home,{recursive:true,force:true})
  }
})
