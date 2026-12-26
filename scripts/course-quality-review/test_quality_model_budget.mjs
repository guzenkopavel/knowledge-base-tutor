// Synthetic, isolated ledger checks. No service or provider calls.
import test from 'node:test'
import assert from 'node:assert/strict'
import { DatabaseSync } from 'node:sqlite'
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { qualityModelBudget } from '../../apps/courses-web/tests/latency-quality.ts'

function fixture(fn, {total=1000, requests=100, caps={tutor:10,grader:10}}={}) {
  const root=mkdtempSync(join(tmpdir(),'quality-model-budget-'))
  const old={HOME:process.env.HOME,COURSES_TTS_DIRECTORY:process.env.COURSES_TTS_DIRECTORY,
    COURSES_QUALITY_MODEL_CAPS:process.env.COURSES_QUALITY_MODEL_CAPS}
  const pilot=join(root,'.local','share','persea-tts-pilot')
  const config=pilot
  mkdirSync(config,{recursive:true})
  writeFileSync(join(config,'pilot.json'),JSON.stringify({total,requests,
    tutor:{perRequest:20,requests:20,microUsd:5000},
    grader:{perRequest:30,requests:20,microUsd:5000}}))
  const db=new DatabaseSync(join(pilot,'cost.sqlite'))
  db.exec(`CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT,
    actual INTEGER,reserve INTEGER);
    CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER);
    CREATE TABLE billing_window(seq INTEGER,through_id INTEGER,covered INTEGER,
    router_micro INTEGER,xai_bound INTEGER);`)
  process.env.HOME=root
  process.env.COURSES_TTS_DIRECTORY=config
  process.env.COURSES_QUALITY_MODEL_CAPS=JSON.stringify(caps)
  const insert=db.prepare('INSERT INTO dispatch VALUES (?,?,?,?,?,?,?)')
  const add=(route,state,reserve,actual=null,slot='s')=>insert.run('fixture',slot,1,route,state,actual,reserve)
  const window=(through,covered,router,xai)=>db.prepare('INSERT INTO billing_window VALUES (1,?,?,?,?)')
    .run(through,covered,router,xai)
  try { fn({db,add,window}) }
  finally {
    db.close()
    for (const [k,v] of Object.entries(old)) {
      if (v===undefined) delete process.env[k]
      else process.env[k]=v
    }
    rmSync(root,{recursive:true,force:true})
  }
}

test('covered historical nominal does not replace reconciled global spend',()=>{
  fixture(({add,window})=>{
    add('G','unknown',2000000)
    add('tutor','sent',100)
    add('memory','sent',500)
    window(3,3,100,20)
    assert.equal(qualityModelBudget('tutor',1,0),true)
    assert.equal(qualityModelBudget('grader',1,0),true)
  })
})

test('uncovered unknown tail is reserved and can block either model',()=>{
  fixture(({add,window})=>{
    add('G','sent',2000000)
    window(1,1,100,20)
    add('memory','unknown',860)
    assert.equal(qualityModelBudget('tutor',1,0),true)
    assert.equal(qualityModelBudget('grader',1,0),false)
    add('memory','unknown',1)
    assert.equal(qualityModelBudget('tutor',1,0),false)
  })
})

test('tail receipt is used when present, otherwise reserve remains',()=>{
  fixture(({db,add,window})=>{
    add('G','sent',2000000)
    window(1,1,100,20)
    add('memory','unknown',900,null,'tail')
    assert.equal(qualityModelBudget('tutor',1,0),false)
    db.prepare('INSERT INTO memory_receipt VALUES (?,?,?,?)').run('fixture','tail',1,1000)
    assert.equal(qualityModelBudget('tutor',1,0),true)
  })
})

test('absolute global ceiling holds even if configured total is larger',()=>{
  fixture(({add,window})=>{
    add('G','sent',1)
    window(1,1,9999990,0)
    assert.equal(qualityModelBudget('tutor',1,0),false)
  },{total:20000000})
})

test('without a window count sent/unknown, exclude unsent',()=>{
  fixture(({add})=>{
    assert.equal(qualityModelBudget('tutor',1,0),true)
    add('G','unknown',970)
    add('G','unsent',500000)
    assert.equal(qualityModelBudget('tutor',1,0),true)
    assert.equal(qualityModelBudget('grader',1,0),true)
    assert.equal(qualityModelBudget('grader',2,0),false)
  })
})

test('route limits, total attempts and per-session caps remain enforced',()=>{
  fixture(({add,window})=>{
    add('tutor','unknown',4990)
    window(1,1,1,0)
    assert.equal(qualityModelBudget('tutor',1,0),false)
    assert.equal(qualityModelBudget('grader',1,0),true)
    assert.equal(qualityModelBudget('grader',1,10),false)
    assert.equal(qualityModelBudget('grader',11,0),false)
  })
  fixture(({add,window})=>{
    add('G','sent',1)
    window(1,100,1,0)
    assert.equal(qualityModelBudget('tutor',1,0),false)
  })
  fixture(({add,window})=>{
    for (let i=0;i<20;i++) add('grader','sent',1,null,String(i))
    window(20,20,20,0)
    assert.equal(qualityModelBudget('grader',1,0),false)
    assert.equal(qualityModelBudget('tutor',1,0),true)
  })
})

test('invalid prior and counts fail closed',()=>{
  fixture(()=>{
    for (const prior of [-1,NaN,Infinity,0.5,Number.MAX_SAFE_INTEGER])
      assert.equal(qualityModelBudget('tutor',1,prior),false)
    for (const count of [-1,NaN,Infinity,0.5,Number.MAX_SAFE_INTEGER])
      assert.equal(qualityModelBudget('grader',count,0),false)
  })
})
