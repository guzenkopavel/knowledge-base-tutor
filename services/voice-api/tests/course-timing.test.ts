import test from 'node:test'
import assert from 'node:assert/strict'
import { createHmac } from 'node:crypto'
import { spawnSync } from 'node:child_process'

test('concurrent call spans retain separate HMAC identities across async work', () => {
  const salt = 'synthetic-test-salt-32-bytes-or-longer'
  const script = `
    import { measureOutput, voiceMark } from './src/course-timing.ts'
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
    await Promise.all([
      measureOutput('private-call-a', 'private-turn-a', async () => {
        await sleep(15); voiceMark('first_pcm'); await sleep(5); voiceMark('release')
      }),
      measureOutput('private-call-b', 'private-turn-b', async () => {
        await sleep(2); voiceMark('cancel'); await sleep(25); voiceMark('release')
      })
    ])
    voiceMark('outside')
  `
  const result = spawnSync(process.execPath, ['--import', 'tsx', '--input-type=module', '-e', script], {
    cwd: new URL('..', import.meta.url),
    env: { ...process.env, COURSE_VOICE_TIMINGS: '1', COURSE_PILOT_TRACE_SALT: salt },
    encoding: 'utf8', timeout: 10000,
  })
  assert.equal(result.status, 0, result.stderr)
  assert.ok(!result.stdout.includes('private-') && !result.stdout.includes(salt))
  const spans = result.stdout.trim().split('\n').filter(line => line.startsWith('voice_span '))
    .map(line => JSON.parse(line.slice('voice_span '.length)))
  const alias = (id: string) => createHmac('sha256', salt).update(id).digest('hex').slice(0, 32)
  assert.equal(spans.length, 4)
  for (const suffix of ['a', 'b']) {
    const own = spans.filter(s => s.call === alias('private-call-' + suffix))
    assert.equal(own.length, 2)
    assert.ok(own.every(s => s.turn === alias('private-turn-' + suffix) &&
      Number.isFinite(s.offset) && s.offset >= 0 && Number.isFinite(s.duration) && s.duration >= 0))
    assert.deepEqual(own.map(s => s.stage), suffix === 'a' ? ['first_pcm', 'release'] : ['cancel', 'release'])
  }
})

test('external stop retains the output identity and suppresses late audio', () => {
  const script = `
    import { measureOutput } from './src/course-timing.ts'
    import { LiveOutput } from './src/course-live.ts'
    import { TurnGate } from './src/turn.ts'
    let enter, resume
    const entered = new Promise(r => enter = r)
    const synthesis = new Promise(r => resume = r)
    const sent = []
    const output = new LiveOutput({type:'course.v2.speak',requestId:'r',deliveryId:'d',contentRev:'h',voice:'auto'},
      new TurnGate(), {
        callId:'c',scopeRev:'s',generation:1,
        post:async e => e.type==='course.v2.speak'
          ? {status:'accepted',contentRev:'h',text:'Hello.'} : {status:'accepted'},
        send:e=>sent.push(e.type), finish(){}, echo(){},
        synthesize:async()=>{enter(); await synthesis; return Buffer.alloc(100)}
      })
    const running = measureOutput('c','r',()=>output.run())
    await entered
    output.stop()
    output.stop()
    resume()
    await running
    if (sent.includes('course.v2.audio') || sent.includes('course.v2.audioEnd')) throw Error('late audio')
  `
  const salt = 'synthetic-test-salt-32-bytes-or-longer'
  const result = spawnSync(process.execPath, ['--import','tsx','--input-type=module','-e',script], {
    cwd: new URL('..', import.meta.url),
    env: { ...process.env, COURSE_VOICE_TIMINGS:'1', COURSE_PILOT_TRACE_SALT:salt },
    encoding:'utf8', timeout:10000,
  })
  assert.equal(result.status,0,result.stderr)
  const spans=result.stdout.split('\n').filter(line=>line.startsWith('voice_span '))
    .map(line=>JSON.parse(line.slice('voice_span '.length)))
  const cancellations=spans.filter(s=>s.stage==='cancel')
  assert.equal(cancellations.length,1)
  assert.equal(cancellations[0].call,createHmac('sha256',salt).update('c').digest('hex').slice(0,32))
  assert.equal(cancellations[0].turn,createHmac('sha256',salt).update('r').digest('hex').slice(0,32))
  assert.ok(!spans.some(s=>s.stage==='first_send'||s.stage==='audio_end'))
})

test('external cancellation precedes shared provider slot release', () => {
  const script = `
    import { measureOutput } from './src/course-timing.ts'
    import { LiveOutput } from './src/course-live.ts'
    import { TurnGate } from './src/turn.ts'
    import { courseSpeech } from './src/providers/course-speech.ts'
    import { sharedTtsBudget, quotaGroup } from './src/providers/tts-budget.ts'
    let enter
    const entered = new Promise(r => enter=r)
    const ledger = {reserve(){return {dispatch(){}, release(){}, unknown(){}}},record(){}}
    const stream = courseSpeech({openrouter:'fixture',googleRoute:'google-vertex/global',
      profiles:{G:{}}},ledger,async (_url,init)=>{
        const body = new ReadableStream({start(controller) {
          init.signal.addEventListener('abort',()=>controller.error(Error('aborted')), {once:true})
        }})
        enter()
        return new Response(body,{headers:{'content-type':'audio/pcm;rate=24000'}})
      })('G','fixture',()=>({run:'r',slot:'s',ordinal:0}))
    const sent=[]
    const output = new LiveOutput({type:'course.v2.speak',requestId:'r',deliveryId:'d',contentRev:'h',voice:'auto'},
      new TurnGate(), {
        callId:'c',scopeRev:'s',generation:1,
        post:async e=>e.type==='course.v2.speak'
          ? {status:'accepted',contentRev:'h',text:'Hello.',externalTts:{allowed:true,version:1,purpose:'feedback'}}
          : {status:'accepted'},
        send:e=>sent.push(e.type), finish(){}, echo(){}, cloud:stream,
      })
    const running=measureOutput('c','r',()=>output.run())
    await entered
    output.stop()
    await running
    if (sent.includes('course.v2.audio') || sent.includes('course.v2.audioEnd')) throw Error('late audio')
    const state=sharedTtsBudget.state(quotaGroup('https://openrouter.ai/api/v1/audio/speech'))
    if(state.running || state.queued) throw Error('slot leaked')
  `
  const result=spawnSync(process.execPath,['--import','tsx','--input-type=module','-e',script],{
    cwd:new URL('..',import.meta.url),
    env:{...process.env,COURSE_VOICE_TIMINGS:'1',COURSE_PILOT_TRACE_SALT:'synthetic-test-salt-32-bytes-or-longer'},
    encoding:'utf8',timeout:10000,
  })
  assert.equal(result.status,0,result.stderr)
  const spans=result.stdout.split('\n').filter(line=>line.startsWith('voice_span '))
    .map(line=>JSON.parse(line.slice('voice_span '.length)))
  const stages=spans.map(s=>s.stage)
  assert.ok(stages.indexOf('slot')>=0,JSON.stringify(stages))
  assert.ok(stages.indexOf('cancel')>stages.indexOf('slot'),JSON.stringify(stages))
  assert.ok(stages.indexOf('release')>stages.indexOf('cancel'),JSON.stringify(stages))
  assert.ok(!stages.includes('audio_end') && !stages.includes('first_send'))
})
