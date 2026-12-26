import test from 'node:test'
import assert from 'node:assert/strict'
import { admit, firstExample, matchesSnapshot, Playback, slotsFrom, voiceSlot } from './latency-memory-voice-logic.ts'

test('bounded unique allocations and unambiguous examples', () => {
  const slots = Array.from({length:24}, (_,i) => `00000000-0000-0000-0000-${String(i).padStart(12,'0')}`)
  const subject = '10000000-0000-0000-0000-000000000000'
  assert.equal(slotsFrom(JSON.stringify(slots),subject).length,24)
  assert.throws(() => slotsFrom(JSON.stringify([...slots.slice(1),slots[1]]),subject))
  assert.equal(firstExample('It is sunny today. It is cold tomorrow.'),'It is sunny today.')
  assert.throws(() => firstExample('Пример о погоде.'))
})

test('each voice claims only its own sealed slot group', () => {
  const slots=Array.from({length:24},(_,i)=>String(i))
  const used:string[]=[]
  for (const [profile,start] of [['G',0],['X',6],['F',12],['L',18]] as const) {
    for (let i=0;i<6;i++) {
      const slot=voiceSlot(slots,profile,used)
      assert.equal(slot,String(start+i))
      used.push(slot!)
    }
    assert.equal(voiceSlot(slots,profile,used),undefined)
  }
})

test('admission checks both per-profile and total conservative holds', () => {
  const cap = {requests:3,microUsd:360000}, tariff = {...cap,perRequest:120000}
  const empty = {calls:0,spent:0}
  assert(admit(2,cap,tariff,empty,empty,1000000,20))
  assert(!admit(4,cap,tariff,empty,empty,1000000,20))
  assert(!admit(2,cap,tariff,{calls:2,spent:240000},empty,1000000,20))
  assert(!admit(2,cap,tariff,empty,{calls:1,spent:900000},1000000,20))
  assert(!admit(2,cap,tariff,empty,{calls:19,spent:0},1000000,20))
  assert(!admit(2,{...cap,microUsd:1},tariff,empty,empty,1000000,20))
})

test('output cursor must match the request and scheduled PCM, reject late audio', () => {
  const p = new Playback()
  p.accept({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
  const audio = {type:'course.v2.audio',requestId:'r',deliveryId:'d',playbackId:'p',
    segment:0,sampleRate:24000,pcm:Buffer.alloc(200).toString('base64')}
  p.accept(audio)
  p.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:0,playedSamples:30})
  assert(p.partial)
  assert(matchesSnapshot(p,[{playback:'p',delivery:'d',segment:0,samples:100}]))
  assert(!matchesSnapshot(p,[{playback:'other',delivery:'d',segment:0,samples:100}]))
  p.accept({type:'course.v2.stop',requestId:'r'})
  p.accept({...audio,segment:1})
  assert(p.invalid)
  assert(!p.partial)
})

test('a cursor cannot exceed or rewind scheduled samples', () => {
  const p = new Playback()
  p.accept({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
  p.accept({type:'course.v2.audio',requestId:'r',deliveryId:'d',playbackId:'p',segment:0,sampleRate:24000,
    pcm:Buffer.alloc(20).toString('base64')})
  p.accept({type:'course.v2.played',requestId:'r',playbackId:'p',segment:0,playedSamples:11})
  assert(p.invalid)
})

test('packet gaps never imply end and protected interruption needs a real remainder', () => {
  const p = new Playback(), rate = 24000
  const frame = (segment:number, seconds:number) => ({type:'course.v2.audio',requestId:'r',
    deliveryId:'d',playbackId:'p',segment,sampleRate:rate,
    pcm:Buffer.alloc(rate*seconds*2).toString('base64')})
  const cursor = (segment:number, playedSamples:number) => ({
    type:'course.v2.played',requestId:'r',playbackId:'p',segment,playedSamples})
  p.accept({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
  // Protected packets are 100 ms and at most 200 ms may be outstanding.
  for (let i=0;i<9;i++) {
    p.accept(frame(i,.1))
    p.accept(cursor(i,rate*.1))
    assert(!p.complete)
  }
  p.accept(frame(9,.1))
  p.accept(cursor(9,rate*.02))
  assert(p.interruptionWindow)
  p.accept(frame(10,.1))
  p.accept(frame(11,.1))
  assert(!p.interruptionWindow) // More than the protected window is not valid evidence.
  p.accept(cursor(9,rate*.1))
  p.accept(cursor(10,rate*.1))
  p.accept(cursor(11,rate*.1))
  assert(!p.complete)
  p.accept({type:'course.v2.audioEnd',requestId:'r',playbackId:'p'})
  assert(p.complete)
  p.accept(frame(12,.1))
  assert(p.invalid)
})
