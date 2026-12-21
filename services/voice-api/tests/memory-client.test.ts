import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { readPairPreferences, readInterviewOutcome, revokeMemoryEvents, appendMemoryInput, MemoryUnavailable,
  memoryTurnId, openMemorySession, prepareMemoryInput, splitMemoryInput } from '../src/memory-client.ts';
import type { ProductAdmission } from '../src/product-access.ts';
import { fixtureEndpoint } from './integration-test-credentials.ts';

const token='temporary-voice-integration-fixture-token';
const sha=(text:string)=>createHash('sha256').update(text).digest('hex');
function identity():ProductAdmission {
  const c=new AbortController();
  return {signal:c.signal,current:()=>!c.signal.aborted,scope:{applicationId:'voice-pilot',tenantId:'pilot',
    recipientId:'device',subjectId:'alice',contactId:'contact',channelId:'web',audience:['device'],
    personaIds:['liora','tatiana'],actions:['call'],revision:'one',expiresAt:Date.now()+60_000}};
}
const contact={characterId:'anna',relationId:'relation-anna',clientSession:'test-'+randomUUID(),channelId:'web',
  audience:'private' as const,sceneId:null,branchId:'main'};

test('long input is split exactly on code-point boundaries without normalizing or truncating',()=>{
  const examples=['р'.repeat(2049),'р'.repeat(16001),'р'.repeat(20000),'р'.repeat(65_536),
    'я'.repeat(15_999)+'😀'+' я', 'a'.repeat(15_999)+'😀'.repeat(2)+' trailing  '];
  for(const text of examples){
    const chunks=splitMemoryInput(text);
    assert.equal(chunks.join(''),text);assert.equal(sha(chunks.join('')),sha(text));
    assert.ok(chunks.every(part=>[...part].length<=16_000));
  }
  assert.throws(()=>splitMemoryInput(''));
  assert.throws(()=>splitMemoryInput('x'.repeat(65_537)));
  assert.throws(()=>splitMemoryInput('bad\ud800'));
  assert.throws(()=>splitMemoryInput('bad\udc00'));
  const body={callId:'call',turnId:'one',sourceId:'first',sourceRevision:1,
    at:'2026-12-14T12:00:00Z',modality:'voice' as const,text:'я'.repeat(16_001)};
  const first=prepareMemoryInput(body),again=prepareMemoryInput(body);
  assert.deepEqual(first,again);assert.equal(new Set(first.map(p=>p.sourceId)).size,2);
  const revision=prepareMemoryInput({...body,sourceRevision:2});
  assert.equal(first[0].sourceId,revision[0].sourceId);assert.notEqual(first[0].eventId,revision[0].eventId);
  assert.notEqual(first[0].sourceId,prepareMemoryInput({...body,callId:'other'})[0].sourceId);
});

const fixturePath=process.env.VOICE_PROFILE_LIVE_FIXTURE;
test('Memory v1 preserves long parts, receipts and idempotent retry for an authorized contact',
  {skip:!fixturePath,timeout:25_000},async()=>{
  const fixture=JSON.parse(await readFile(fixturePath!,'utf8')) as {ports:Record<string,number>};
  const endpoint=fixtureEndpoint(`http://127.0.0.1:${fixture.ports.memory}/v1`,['memory'],token,3000);
  const admission=identity();
  const foreign:ProductAdmission={...admission,scope:{...admission.scope,applicationId:'other'}};
  await assert.rejects(openMemorySession({...endpoint,applicationId:'other'},foreign,contact,'open-'+randomUUID()),MemoryUnavailable);
  const session=await openMemorySession(endpoint,admission,contact,'open-'+randomUUID());
  assert.equal(session.access.write,true);assert.equal(session.contact.relationId,'relation-anna');
  assert.equal(JSON.stringify(session).includes('write_ref'),false);
  await assert.rejects(openMemorySession(endpoint,admission,{...contact,relationId:'other'},'open-'+randomUUID()),MemoryUnavailable);
  const examples=['р'.repeat(2049),'р'.repeat(16001),'р'.repeat(20000),'р'.repeat(65_536),
    'я'.repeat(15_999)+'😀'+' я'];
  let minimumSeq=session.lastSeq;
  for(const [index,text] of examples.entries()){
    const parts=prepareMemoryInput({callId:'call-'+randomUUID(),turnId:'turn-'+index,sourceId:'speech',sourceRevision:1,
      at:new Date().toISOString(),modality:'voice',text});
    const receipts=[];
    for(const part of parts){
      const saved=await appendMemoryInput(endpoint,admission,session,part);
      assert.ok(saved.seq>minimumSeq);minimumSeq=saved.seq;receipts.push(saved);
    }
    assert.deepEqual(await appendMemoryInput(endpoint,admission,session,parts[0]),receipts[0]);
    const response=await fetch(endpoint.baseUrl+'/sessions/'+session.sessionId+'/recall',{method:'POST',
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json','X-Companion-Tenant':'pilot'},
      body:JSON.stringify({lookup:{by_refs:receipts.map(r=>r.source)},purpose:'direct_answer',limit:32})});
    assert.equal(response.status,200);
    const body=await response.json() as {hits:{evidence:{ref:{id:string}};text:string}[]};
    const restored=receipts.map(r=>body.hits.find(h=>h.evidence.ref.id===r.source.id)?.text).join('');
    assert.equal(sha(restored),sha(text));assert.equal(restored,text);
    await assert.rejects(appendMemoryInput(endpoint,admission,session,{...parts[0],text:'different'}),MemoryUnavailable);
  }
  const other:ProductAdmission={...admission,scope:{...admission.scope,contactId:'other'}};
  await assert.rejects(appendMemoryInput(endpoint,other,session,prepareMemoryInput({callId:'last',turnId:'last',sourceId:'last',
    sourceRevision:1,at:new Date().toISOString(),modality:'text',text:'hello'})[0]),MemoryUnavailable);
});

test('a session never accepts a packet older than an acknowledged write or revocation',async t=>{
  const admission=identity();admission.scope.actions.push('memory.manage');
  const endpoint=fixtureEndpoint('http://127.0.0.1:23456/v1',['memory']);
  const stamp={version:1,policy_epoch:1,branch_rev:1};
  const source={authority:'service',id:'accepted',rev:1};
  const requests:{min_version:number;already_present?:unknown[]}[]=[];
  let packetVersion=1;
  t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
    const body=JSON.parse(String(options.body));
    if(url.endsWith('/sessions'))return Response.json({session_id:'s',stamp,last_seq:0,write_ref:'w',
      access:{write:true,read:true},scope:{tenant:'pilot',user:'alice',persona:'anna',relation:'relation-anna',
        channel:'web',audience:'private',scene:null,branch:'main'}});
    if(url.endsWith('/events'))return Response.json({receipt_id:'saved',stamp:{...stamp,version:2},
      applied:'accepted',seq:1,source,area:'relation'});
    if(url.endsWith('/event-revocations'))return Response.json({receipt_id:'gone',stamp:{...stamp,version:3},
      session_id:'s',source_ids:body.source_ids,applied:'revoked'});
    assert.ok(url.endsWith('/context'));
    requests.push(body);
    return Response.json({packet_id:'p',stamp:{...stamp,version:packetVersion},
      expires_at:new Date(Date.now()+60_000).toISOString(),blocks:[]});
  });
  const session=await openMemorySession(endpoint,admission,contact,'open');
  const [part]=prepareMemoryInput({callId:'call',turnId:'one',sourceId:'first',sourceRevision:1,
    at:new Date().toISOString(),modality:'voice',text:'Привет!'});
  const read=()=>readPairPreferences(endpoint,admission,session,'call',2,admission.signal);
  await appendMemoryInput(endpoint,admission,session,part);
  await assert.rejects(read(),MemoryUnavailable);
  assert.equal(requests[0].min_version,2);
  assert.deepEqual(requests[0].already_present,[source]);
  await revokeMemoryEvents(endpoint,admission,session,[part.sourceId],'revoke');
  packetVersion=2;
  await assert.rejects(read(),MemoryUnavailable);
  assert.equal(requests[1].min_version,3);
  assert.equal(requests[1].already_present,undefined);
});

test('one projection checks the exact turn, session, stamp, deadline and enum without fallback',async t=>{
  const admission=identity(),endpoint=fixtureEndpoint('http://127.0.0.1:23456/v1',['memory']);
  const stamp={version:3,policy_epoch:1,branch_rev:1};
  const requests:{turn_id:string;min_version:number}[]=[];
  let change:Record<string,unknown>={};
  t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
    if(url.endsWith('/sessions'))return Response.json({session_id:'s',stamp,last_seq:0,write_ref:null,
      access:{write:false,read:true},scope:{tenant:'pilot',user:'alice',persona:'anna',relation:'relation-anna',
        channel:'web',audience:'private',scene:null,branch:'main'}});
    const body=JSON.parse(String(options.body));requests.push(body);
    assert.ok(url.endsWith('/sessions/s/address-preference'));
    return Response.json({session_id:'s',turn_id:body.turn_id,stamp:{...stamp,version:4},
      address:'familiar',expires_at:new Date(Date.now()+60_000).toISOString(),...change});
  });
  const session=await openMemorySession(endpoint,admission,contact,'open');
  const read=()=>readPairPreferences(endpoint,admission,session,'call',2,admission.signal,'address');
  assert.equal((await read()).address,'familiar');
  assert.deepEqual(requests[0],{turn_id:requests[0].turn_id,min_version:3,policy_epoch:1,branch_rev:1});
  change={address:null};
  assert.equal((await read()).address,undefined);
  assert.equal(requests[1].min_version,4);
  const wrong=[{session_id:'other'},{turn_id:'other'},{stamp},{stamp:{...stamp,version:4,policy_epoch:2}},
    {stamp:{...stamp,version:4,branch_rev:2}},{address:'instructions'},{profile:'x'},{expires_at:new Date(0).toISOString()}];
  for(change of wrong)await assert.rejects(read(),MemoryUnavailable);
  assert.equal(requests.length,2+wrong.length);
});

test('reading an outcome uses its own permissions and falls back only to an enabled legacy route on 404',async t=>{
  const admission=identity(),endpoint=fixtureEndpoint('http://127.0.0.1:23456/v1',['memory']);
  const stamp={version:3,policy_epoch:1,branch_rev:1};
  const requests:{path:string;body:Record<string,unknown>}[]=[];
  let status=200;
  let version=4;
  t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
    if(url.endsWith('/sessions'))return Response.json({session_id:'s',stamp,last_seq:0,write_ref:null,
      access:{write:false,read:true},scope:{tenant:'pilot',user:'alice',persona:'anna',relation:'relation-anna',
        channel:'web',audience:'private',scene:null,branch:'main'}});
    const path=new URL(url).pathname;
    requests.push({path,body:JSON.parse(String(options.body))});
    if(path.endsWith('/plan-followup'))return Response.json({status:'outcome',outcome:'good'});
    assert.ok(path.endsWith('/sessions/s/plan-outcome'));
    return status===200?Response.json({status:'unknown',stamp:{...stamp,version}}):
      Response.json({code:'unavailable'},{status});
  });
  const session=await openMemorySession(endpoint,admission,contact,'open');
  const turn=memoryTurnId('call',2);
  const period={from:'2026-12-10T00:00:00Z',before:'2026-12-11T00:00:00Z'};
  const read=(legacy=false)=>readInterviewOutcome(endpoint,admission,session,turn,period,admission.signal,legacy);
  assert.equal((await read()).status,'unknown');
  assert.deepEqual(requests[0].body,{event_from:period.from,event_before:period.before,min_version:3});
  version=3;
  await assert.rejects(read(true),MemoryUnavailable);
  assert.equal(requests[1].body.min_version,4);
  status=403;
  await assert.rejects(read(true),MemoryUnavailable);
  status=404;
  await assert.rejects(read(),MemoryUnavailable);
  assert.equal(requests.length,4);
  assert.deepEqual(await read(true),{status:'outcome',outcome:'good'});
  assert.deepEqual(requests[5],{path:'/v1/sessions/s/plan-followup',
    body:{turn_id:turn,op:'outcome',event_from:period.from,event_before:period.before}});
});

test('personal address explicitly selects its own route and never falls back to the legacy route',async t=>{
  const admission=identity(),endpoint=fixtureEndpoint('http://127.0.0.1:23456/v1',['memory']);
  const stamp={version:3,policy_epoch:1,branch_rev:1},paths:string[]=[];let available=true;
  t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
    paths.push(url);
    if(url.endsWith('/sessions'))return Response.json({session_id:'s',stamp,last_seq:0,write_ref:null,
      access:{write:false,read:true},scope:{tenant:'pilot',user:'alice',persona:'anna',relation:'relation-anna',
        channel:'web',audience:'private',scene:null,branch:'main'}});
    assert.ok(url.endsWith('/sessions/s/personal-address-preference'));
    if(!available)return new Response(null,{status:404});
    const body=JSON.parse(String(options.body));
    return Response.json({session_id:'s',turn_id:body.turn_id,stamp,address:'formal',
      expires_at:new Date(Date.now()+60_000).toISOString()});
  });
  const session=await openMemorySession(endpoint,admission,contact,'open');
  const read=()=>readPairPreferences(endpoint,admission,session,'call',1,admission.signal,'personal-address');
  assert.equal((await read()).address,'formal');available=false;
  await assert.rejects(read(),MemoryUnavailable);
  assert.equal(paths.length,3);assert.ok(paths.slice(1).every(path=>path.endsWith('/personal-address-preference')));
});
