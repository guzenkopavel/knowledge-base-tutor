import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { Ajv2020 } from 'ajv/dist/2020.js'
import { learning, LearningFailure } from './learning.ts'
const read = (file:string) => JSON.parse(readFileSync(new URL(file,import.meta.url),'utf8'))
const examples = read('./examples/learning.v2.json')
const ajv = () => new Ajv2020({strict:false,validateFormats:false})
test('strict manifest for both subjects', () => {
  const valid = ajv().compile<{entry:string,steps:Record<string,{type:string}>}>(read('./manifest.v2.schema.json'))
  for (const subject of ['physics','appsec']) {
    const manifest = read('./examples/manifest.v2.'+subject+'.json')
    assert.ok(valid(manifest),JSON.stringify(valid.errors))
    manifest.steps[manifest.entry].type='request.v1'
    assert.equal(valid(manifest),false)
  }
})
test('Library examples and Courses projections', () => {
  const lib=read('../knowledge-contracts/examples.json')
  for (const [api,valid,invalid] of [
    ['../knowledge-contracts/openapi.json',lib.valid,lib.invalid],
    ['./openapi.v2.json',Object.entries(examples).map(([schema,value])=>({schema,value})),
      [{schema:'Receipt',value:{...examples.Receipt,evaluationRef:'private'}}]],
  ]) {
    const validator=ajv().addSchema(read(api),'api')
    for (const {schema,value} of [...valid,...invalid]) {
      const check=validator.getSchema('api#/components/schemas/'+schema)
      assert.ok(check,schema)
      assert.equal(check(value),valid.some((s:any)=>s.value===value),schema+JSON.stringify(check.errors))
    }
  }
})
test('conflicts, invalid revision and timeout never resubmit', async t=>{
  const calls:string[]=[]
  t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{
    calls.push(init.method+' '+url)
    if(init.method==='GET')return Response.json(examples.Receipt)
    const headers=new Headers(init.headers)
    assert.equal(headers.get('If-Match'),'"4"')
    assert.equal(headers.get('Idempotency-Key'),'request1')
    if(calls.length===3) throw new TypeError('timeout')
    return Response.json(calls.length===1?examples.Error:{code:'invalid_input'},{status:calls.length===1?409:422})
  })
  for(const status of [409,422,0]){
    await assert.rejects(learning('submit',{id:'e'},examples.Submission,{key:'request1',csrf:'c',version:4}),
      (e:unknown)=>e instanceof LearningFailure && e.status===status && e.key==='request1')
  }
  assert.deepEqual(await learning('operation',{key:'request1'}),examples.Receipt)
  assert.deepEqual(calls,[...Array(3).fill('POST /v2/courses/enrollments/e/submissions'),'GET /v2/courses/operations/request1'])
})
