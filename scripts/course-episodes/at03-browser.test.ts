import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { boundaryToken, exampleMatches, matchesScheduledPrefix, runSteps, safeReceipt, steps, weatherLine } from './at03-browser-logic.ts'
import { Playback, matchesSnapshot } from '../../apps/courses-web/tests/latency-memory-voice-logic.ts'

test('canonical Python and browser plans agree without invoking the operator',()=>{
  const root=fileURLToPath(new URL('../../',import.meta.url))
  const plan=JSON.parse(execFileSync(root+'.venv/bin/python',['-B','-c',
    'import json; from episode_at03 import STEP_IDS,STEPS; print(json.dumps(list(zip(STEP_IDS,(s[0] for s in STEPS)))))'],
    {cwd:root,encoding:'utf8',env:{PATH:process.env.PATH,PYTHONPATH:root+'scripts/course-episodes'}})) as [string,string][]
  assert.deepEqual(steps.map(s=>[s.id,s.scope]),plan)
  assert.equal(steps.filter(s=>s.kind==='message').length,19)
  assert.deepEqual(steps.filter(s=>s.voice).map(s=>s.voice),['L','G','X','F','L','L','L','L'])
  assert.equal(new Set(steps.map(s=>s.id)).size,steps.length)
})

test('weather requires an actual observation, exact repetition and a distinct second observation',()=>{
  const first='The sky is clear and a cool breeze is blowing.'
  const second='It is raining steadily in the city this morning.'
  assert.equal(weatherLine(first),first)
  assert(exampleMatches('first',first))
  assert(exampleMatches('repeat',first,first))
  assert(!exampleMatches('repeat','The sky is clear and a cool breeze blows.',first))
  assert(exampleMatches('other',second,first))
  assert(exampleMatches('other','It is snowing outside.',first))
  assert(!exampleMatches('other','A cool breeze is blowing and the sky is clear.',first))
  for (const idiom of ["It is raining cats and dogs in that story.",
    'I will take a rain check on the meeting.',
    'The weather is a topic for our next lesson.',
    'The sky is the limit for your learning today.']) assert.equal(weatherLine(idiom),undefined)
})

test('semantic uncertainty continues, but an integrity failure stops before the next operation',async()=>{
  const calls:string[]=[], checkpoints:string[]=[]
  const result=await runSteps(async step=>{
    calls.push(step.id)
    if(step.id==='correction_viola')return 'unproven'
    if(step.id==='addition_guitar')throw Error('transport')
    return 'confirmed'
  },(step,status)=>{checkpoints.push(step.id+':'+status)})
  assert.equal(result.status,'unproven')
  const prefix=steps.slice(0,steps.findIndex(s=>s.id==='addition_guitar')+1).map(s=>s.id)
  assert.deepEqual(calls,prefix)
  assert.deepEqual(checkpoints,prefix.map(id=>id+':'+
    (id==='correction_viola'?'unproven':id==='addition_guitar'?'failed':'confirmed')))
  assert.equal(result.results.at(-1)?.status,'failed')
})

test('receipt and PCM proof fail closed on missing or mismatched binding',()=>{
  const p={journal:true,provenance:true,commitments:true,commitmentState:'not_required',failure:null,expectedCommitments:null,observedCommitments:null}
  assert(safeReceipt(p))
  assert(!safeReceipt({...p,provenance:false}))
  assert(!safeReceipt({...p,expectedCommitments:2,observedCommitments:1}))
  assert(safeReceipt({...p,commitmentState:'confirmed',expectedCommitments:2,observedCommitments:2}))
  assert(safeReceipt({...p,commitmentState:'unproven',commitments:false,expectedCommitments:2}))
  assert(!safeReceipt({...p,commitmentState:'confirmed',expectedCommitments:2,observedCommitments:1}))
  assert(!safeReceipt({...p,commitmentState:'unproven',commitments:false,failure:'provenance'}))
  const playback=new Playback()
  playback.accept({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
  playback.accept({type:'course.v2.audio',requestId:'r',deliveryId:'d',playbackId:'p',
    segment:0,sampleRate:24000,pcm:Buffer.alloc(4800).toString('base64')})
  assert(matchesSnapshot(playback,[{playback:'p',delivery:'d',segment:0,samples:2400}]))
  assert(!matchesSnapshot(playback,[{playback:'p',delivery:'foreign',segment:0,samples:2400}]))
  playback.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:0,playedSamples:2401})
  assert(playback.invalid)
})

test('boundary token retains the complete Python wire shape',()=>{
  const token=Buffer.from(JSON.stringify({kind:'correction'})).toString('base64url')+'.'+'a'.repeat(64)
  assert(boundaryToken(token))
  for(const bad of ['a'.repeat(64),token+'.extra',token.replace('.','/'), 'x'.repeat(4097)])
    assert(!boundaryToken(bad))
})

test('scheduled prefix tolerates only a zero-cursor unscheduled tail',()=>{
  const p=new Playback()
  p.accept({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
  for(let segment=0;segment<2;segment++)
    p.accept({type:'course.v2.audio',requestId:'r',deliveryId:'d',playbackId:'p',
      segment,sampleRate:24000,pcm:Buffer.alloc(4800).toString('base64')})
  p.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:0,playedSamples:1200})
  const s=[{playback:'p',delivery:'d',segment:0,samples:2400}]
  assert(matchesScheduledPrefix(p,s))
  assert(!matchesScheduledPrefix(p,[{...s[0],delivery:'other'}]))
  p.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:0,playedSamples:2400})
  p.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:1,playedSamples:1})
  assert(!matchesScheduledPrefix(p,s))
})
