import test from 'node:test'
import assert from 'node:assert/strict'
import {TtsBudget,TtsBudgetError,TTS_BUDGET_LIMITS} from '../src/providers/tts-budget.ts'

test('AT06 quota full, timeout, owner stop and subsequent admission',async()=>{
  assert.equal(TTS_BUDGET_LIMITS.maxConcurrent,1)
  const budget=new TtsBudget()
  const a=new AbortController(),b=new AbortController()
  const req=(owner:string,signal:AbortSignal)=>({group:'shared',owner,kind:'prefetch' as const,signal})
  const held=await budget.acquire(req('a',a.signal))
  const start=performance.now()
  const pending=Array.from({length:TTS_BUDGET_LIMITS.maxQueued},(_,i)=>
    assert.rejects(budget.acquire(req('wait-'+i,b.signal)),
      e=>e instanceof TtsBudgetError&&e.code==='queue_timeout'))
  await assert.rejects(budget.acquire(req('overflow',b.signal)),
    e=>e instanceof TtsBudgetError&&e.code==='queue_full')
  await Promise.all(pending)
  assert.ok(performance.now()-start>=TTS_BUDGET_LIMITS.prefetchWaitMs-5)
  assert.deepEqual(budget.state('shared'),{running:1,queued:0})
  budget.stopOwner('a')
  assert.equal(held.signal.aborted,true)
  held.release()
  const next=await budget.acquire(req('c',b.signal))
  next.release()
  assert.deepEqual(budget.state('shared'),{running:0,queued:0})
})
