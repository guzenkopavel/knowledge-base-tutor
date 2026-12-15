import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer, type Server } from 'node:http';
import { mkdtemp, readFile, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { MemoryJournal } from '../src/memory-journal.ts';
import { appendMemoryInput, MemoryUnavailable, openMemorySession, prepareMemoryInput } from '../src/memory-client.ts';
import type { ProductAdmission } from '../src/product-access.ts';
import { fixtureEndpoint } from './integration-test-credentials.ts';

const token='only-a-test-token';
function identity(subject='alice'):{admission:ProductAdmission;controller:AbortController} {
  const controller=new AbortController();
  return {controller,admission:{signal:controller.signal,current:()=>!controller.signal.aborted,
    scope:{applicationId:'voice-pilot',tenantId:'pilot',recipientId:'device',subjectId:subject,
      contactId:'contact',channelId:'web',audience:['device'],personaIds:['liora'],actions:['call','memory.manage'],
      revision:'one',expiresAt:Date.now()+60_000}}};
}
const contact=(clientSession:string)=>({characterId:'anna',relationId:'relation-anna',clientSession,channelId:'web',
  audience:'private' as const,sceneId:null,branchId:'main'});
const turn=(text:string)=>({callId:'call-one',turnId:'one',sourceId:'first',sourceRevision:1,
  at:'2026-12-14T12:00:00Z',modality:'voice' as const,text});

async function fixture(){
  let revokeMode:'wrong-session'|'partial'|'ok'='ok';
  const events=new Map<string,{body:unknown;receipt:unknown}>();let failFirst=false;let delayMs=0;let seq=0;let attempts=0;
  const server=createServer(async(req,res)=>{
    const chunks:Buffer[]=[];for await(const chunk of req)chunks.push(Buffer.from(chunk));
    const body=JSON.parse(Buffer.concat(chunks).toString('utf8'));
    if(req.url==='/v1/sessions'){
      res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({session_id:'session',
        scope:{tenant:'pilot',user:body.select.user,persona:body.select.persona,relation:'relation-anna',channel:'web',
          audience:body.select.audience,scene:null,branch:'main'},stamp:{version:1,policy_epoch:1,branch_rev:1},
        last_seq:0,write_ref:'write-ref',access:{read:true,write:true}}));return;
    }
    if(req.url==='/v1/sessions/session/address-preference'){
      res.writeHead(200,{'content-type':'application/json'});
      res.end(JSON.stringify({session_id:'session',turn_id:body.turn_id,stamp:{version:body.min_version,policy_epoch:1,branch_rev:1},
        expires_at:new Date(Date.now()+60_000).toISOString(),address:'formal'}));return;
    }
    if(req.url==='/v1/sessions/session/commands'){
      res.writeHead(200,{'content-type':'application/json'});
      res.end(JSON.stringify({receipt_id:'saved',stamp:{version:2,policy_epoch:1,branch_rev:1},applied:'accepted',
        area:'relation',record_id:'address',record_rev:1,revised_at:new Date().toISOString()}));return;
    }
    if(req.url==='/v1/sessions/session/event-revocations'){
      res.writeHead(200,{'content-type':'application/json'});
      res.end(JSON.stringify({receipt_id:'revoked',stamp:{version:2,policy_epoch:1,branch_rev:1},applied:'revoked',
        session_id:revokeMode==='wrong-session'?'neighbor':'session',
        source_ids:revokeMode==='partial'?body.source_ids.slice(1):body.source_ids}));
      return;
    }
    if(req.url==='/v1/sessions/session/events'){
      attempts++;
      const event=body.event,key=event.meta.event_id;
      let existing=events.get(key);
      if(existing&&JSON.stringify(existing.body)!==JSON.stringify(body)){res.writeHead(409);res.end();return;}
      if(!existing){
        seq++;existing={body,receipt:{receipt_id:'receipt-'+seq,stamp:{version:1,policy_epoch:1,branch_rev:1},
          applied:'accepted',seq,source:{authority:'service',id:'source-'+seq,rev:event.meta.source_rev},area:'relation'}};
        events.set(key,existing);
      }
      if(failFirst){failFirst=false;req.socket.destroy();return;}
      if(delayMs)await new Promise(resolve=>setTimeout(resolve,delayMs));
      res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify(existing.receipt));return;
    }
    res.writeHead(404);res.end();
  });
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve));
  const address=server.address();if(!address||typeof address==='string')throw new Error('test server unavailable');
  const endpoint=fixtureEndpoint(`http://127.0.0.1:${address.port}/v1`,['memory'],token);
  return {endpoint,events,simulate:(mode:typeof revokeMode)=>{revokeMode=mode;},fail:()=>{failFirst=true;},delay:(ms:number)=>{delayMs=ms;},attempts:()=>attempts,
    close:()=>new Promise<void>((resolve,reject)=>(server as Server).close(error=>error?reject(error):resolve()))};
}

test('a lost receipt survives restart, prevents parallel reads and retries identical parts',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-journal-'));
  const a=identity(),b=identity(),other=identity('bob');
  const first=await openMemorySession(fx.endpoint,a.admission,contact('session-a'),'open-a');
  const parallel=await openMemorySession(fx.endpoint,b.admission,contact('session-b'),'open-b');
  const stranger=await openMemorySession(fx.endpoint,other.admission,contact('session-c'),'open-c');
  let journal=await MemoryJournal.open(dir);
  try {
    const existing=journal.readLease(b.admission,parallel),unrelated=journal.readLease(other.admission,stranger);
    const text='я'.repeat(15_999)+'😀'+'b'.repeat(9000)+'  ';
    const job=await journal.reserve(a.admission,first,turn(text));
    assert.equal(existing.current(),false);assert.equal(existing.signal.aborted,true);
    assert.equal(unrelated.current(),true);
    assert.throws(()=>journal.readLease(b.admission,parallel),MemoryUnavailable);
    assert.deepEqual(await journal.pending(b.admission,parallel),[]);
    await assert.rejects(journal.status(b.admission,parallel,job.group),MemoryUnavailable);
    fx.fail();
    await assert.rejects(journal.flush(fx.endpoint,a.admission,first,job.group),MemoryUnavailable);
    assert.equal(fx.events.size,1);
    assert.deepEqual(await journal.status(a.admission,first,job.group),{status:'pending',receipts:0});
    await assert.rejects(MemoryJournal.open(dir),MemoryUnavailable);
    await journal.close();
    journal=await MemoryJournal.open(dir);
    assert.throws(()=>journal.readLease(b.admission,parallel),MemoryUnavailable);
    assert.deepEqual(await journal.pending(a.admission,first),[{group:job.group,status:'pending'}]);
    await journal.flush(fx.endpoint,a.admission,first,job.group);
    assert.equal(fx.attempts(),3);assert.equal(fx.events.size,2);
    const restored=[...fx.events.values()].map(item=>(item.body as {event:{data:{text:string}}}).event.data.text).join('');
    assert.equal(restored,text);
    assert.deepEqual(await journal.status(a.admission,first,job.group),{status:'complete',receipts:2});
    const readable=journal.readLease(b.admission,parallel);assert.equal(readable.current(),true);readable.dispose();
    unrelated.dispose();
    assert.equal((await stat(join(dir,'journal.sqlite'))).mode&0o077,0);
    assert.deepEqual(await journal.reserve(a.admission,first,turn(text)),{group:job.group,status:'complete'});
    const again=journal.readLease(a.admission,first);again.dispose();
    await assert.rejects(journal.reserve(a.admission,first,turn(text+'x')),MemoryUnavailable);
  } finally {await journal.close();await fx.close();}
});

test('revocation and expiration delete pending payload and keep the subject blocked',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-journal-'));
  const original=identity(),renewed=identity();
  const s=await openMemorySession(fx.endpoint,original.admission,contact('session-a'),'open-a');
  const r=await openMemorySession(fx.endpoint,renewed.admission,contact('session-a'),'open-b');
  let journal=await MemoryJournal.open(dir,{ttlMs:120});
  try {
    const job=await journal.reserve(original.admission,s,turn('a'.repeat(16_001)));
    original.controller.abort();
    await assert.rejects(journal.flush(fx.endpoint,original.admission,s,job.group),MemoryUnavailable);
    assert.equal(fx.events.size,0);
    // Both admission revocation and deadline expiration fail closed across restart.
    await new Promise(resolve=>setTimeout(resolve,150));
    assert.deepEqual(await journal.pending(renewed.admission,r),[{group:job.group,status:'blocked'}]);
    assert.throws(()=>journal.readLease(renewed.admission,r),MemoryUnavailable);
    await journal.close();journal=await MemoryJournal.open(dir);
    assert.deepEqual(await journal.status(renewed.admission,r,job.group),{status:'blocked',receipts:0});
    await assert.rejects(journal.flush(fx.endpoint,renewed.admission,r,job.group),MemoryUnavailable);
    assert.throws(()=>journal.readLease(renewed.admission,r),MemoryUnavailable);
  } finally {await journal.close();await fx.close();}
});

test('different calls for the same contact cannot write later input before an earlier pending group',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-journal-'));
  const firstUser=identity(),secondUser=identity();
  const a=await openMemorySession(fx.endpoint,firstUser.admission,contact('session-a'),'open-a');
  const b=await openMemorySession(fx.endpoint,secondUser.admission,contact('session-b'),'open-b');
  const journal=await MemoryJournal.open(dir);
  try{
    const first=await journal.reserve(firstUser.admission,a,turn('first'));
    const second=await journal.reserve(secondUser.admission,b,{...turn('second'),callId:'call-two'});
    await assert.rejects(journal.flush(fx.endpoint,secondUser.admission,b,second.group),MemoryUnavailable);
    assert.equal(fx.events.size,0);
    await journal.flush(fx.endpoint,firstUser.admission,a,first.group);
    assert.throws(()=>journal.readLease(secondUser.admission,b),MemoryUnavailable);
    await journal.flush(fx.endpoint,secondUser.admission,b,second.group);
    assert.deepEqual([...fx.events.values()].map(item=>(item.body as {event:{data:{text:string}}}).event.data.text),['first','second']);
    const read=journal.readLease(firstUser.admission,a);read.dispose();
  }finally{await journal.close();await fx.close();}
});

test('expiration aborts an in-flight write and never submits the next part',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-journal-'));
  const who=identity(),session=await openMemorySession(fx.endpoint,who.admission,contact('session-a'),'open-a');
  const journal=await MemoryJournal.open(dir,{ttlMs:120});
  try{
    const job=await journal.reserve(who.admission,session,turn('a'.repeat(16_001)));
    fx.delay(300);
    await assert.rejects(journal.flush(fx.endpoint,who.admission,session,job.group),MemoryUnavailable);
    assert.equal(fx.attempts(),1);
    assert.deepEqual(await journal.status(who.admission,session,job.group),{status:'blocked',receipts:0});
    assert.throws(()=>journal.readLease(who.admission,session),MemoryUnavailable);
  }finally{await journal.close();await fx.close();}
});

test('a management grant and a complete receipt are required, one outstanding group still blocks reads',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-journal-'));
  const a=identity().admission;
  const session=await openMemorySession(fx.endpoint,a,contact('session-a'),'open-a');
  const journal=await MemoryJournal.open(dir);
  try{
    const first=await journal.reserve(a,session,turn('x'.repeat(16_001)));
    const second=await journal.reserve(a,session,{...turn('other'),sourceId:'second'});
    const denied:ProductAdmission={...a,scope:{...a.scope,actions:['call']}};
    await assert.rejects(journal.revoke(fx.endpoint,denied,session,first.group),MemoryUnavailable);
    for(const mode of ['wrong-session','partial'] as const){
      fx.simulate(mode);
      await assert.rejects(journal.revoke(fx.endpoint,a,session,first.group),MemoryUnavailable);
      assert.throws(()=>journal.readLease(a,session),MemoryUnavailable);
    }
    fx.simulate('ok');
    await journal.revoke(fx.endpoint,a,session,first.group);
    assert.throws(()=>journal.readLease(a,session),MemoryUnavailable);
    await journal.flush(fx.endpoint,a,session,second.group);
    journal.readLease(a,session).dispose();
    await assert.rejects(journal.flush(fx.endpoint,a,session,first.group),MemoryUnavailable);
    assert.equal(fx.attempts(),1);
  }finally{await journal.close();await fx.close();}
});

const liveFixture=process.env.VOICE_PROFILE_LIVE_FIXTURE;
test('real Memory v1: a lost response and process restart preserve and complete the same long input',
  {skip:!liveFixture,timeout:25_000},async()=>{
  const fixture=JSON.parse(await readFile(liveFixture!,'utf8')) as {ports:Record<string,number>};
  const real=`http://127.0.0.1:${fixture.ports.memory}`;
  let lose=true,loseRevoke=false;const revocations:string[]=[];const sources=new Map<string,{authority:'service';id:string;rev:number}>();
  const proxy=createServer(async(req,res)=>{
    try{
      const chunks:Buffer[]=[];for await(const chunk of req)chunks.push(Buffer.from(chunk));
      const headers:Record<string,string>={};
      for(const key of ['authorization','content-type','idempotency-key','x-companion-tenant']){
        const value=req.headers[key];if(typeof value==='string')headers[key]=value;
      }
      const response=await fetch(real+req.url,{method:req.method,headers,body:Buffer.concat(chunks)});
      const data=Buffer.from(await response.arrayBuffer());
      if(req.url?.endsWith('/events')&&response.ok){
        const result=JSON.parse(data.toString('utf8')) as {source:{authority:'service';id:string;rev:number}};
        sources.set(result.source.id,result.source);
        if(lose){lose=false;req.socket.destroy();return;}
      }
      if(req.url?.endsWith('/event-revocations')&&response.ok){
        revocations.push(JSON.parse(data.toString('utf8')).receipt_id);
        if(loseRevoke){loseRevoke=false;req.socket.destroy();return;}
      }
      res.writeHead(response.status,{'content-type':'application/json'});res.end(data);
    }catch{res.writeHead(502);res.end();}
  });
  await new Promise<void>(resolve=>proxy.listen(0,'127.0.0.1',resolve));
  const address=proxy.address();if(!address||typeof address==='string')throw new Error('test server unavailable');
  const endpoint=fixtureEndpoint(`http://127.0.0.1:${address.port}/v1`,['memory'],undefined,3000);
  const who=identity(),selected=contact('journal-'+Date.now());
  const intention='open-journal-'+Date.now();
  let session=await openMemorySession(endpoint,who.admission,selected,intention);
  const dir=await mkdtemp(join(tmpdir(),'voice-real-journal-'));
  let journal=await MemoryJournal.open(dir);
  try{
    const text='я'.repeat(15_999)+'😀'+'b'.repeat(9000)+'  ';
    const input={...turn(text),callId:'call-'+Date.now(),at:new Date().toISOString()};
    const job=await journal.reserve(who.admission,session,input);
    await assert.rejects(journal.flush(endpoint,who.admission,session,job.group),MemoryUnavailable);
    assert.equal(sources.size,1);
    await journal.close();journal=await MemoryJournal.open(dir);
    const originalSession=session.sessionId;
    session=await openMemorySession(endpoint,who.admission,selected,intention);
    assert.equal(session.sessionId,originalSession);
    assert.throws(()=>journal.readLease(who.admission,session),MemoryUnavailable);
    await journal.flush(endpoint,who.admission,session,job.group);
    assert.deepEqual(await journal.status(who.admission,session,job.group),{status:'complete',receipts:2});
    assert.equal(sources.size,2);
    const response=await fetch(endpoint.baseUrl+'/sessions/'+session.sessionId+'/recall',{method:'POST',
      headers:{Authorization:'Bearer '+endpoint.token,'Content-Type':'application/json','X-Companion-Tenant':'pilot'},
      body:JSON.stringify({lookup:{by_refs:[...sources.values()]},purpose:'direct_answer',limit:32})});
    assert.equal(response.status,200);
    const body=await response.json() as {hits:{evidence:{ref:{id:string}};text:string}[]};
    const restored=[...sources.values()].map(ref=>body.hits.find(hit=>hit.evidence.ref.id===ref.id)?.text).join('');
    assert.equal(restored,text);
    await assert.rejects(journal.reserve(who.admission,session,{...input,sourceRevision:2,text:'short correction'}),MemoryUnavailable);
    assert.equal(sources.size,2);
    const revised='новая'.repeat(4000)+' 😀';
    const correction=await journal.reserve(who.admission,session,{...input,sourceRevision:2,text:revised});
    await journal.flush(endpoint,who.admission,session,correction.group);
    assert.deepEqual(await journal.status(who.admission,session,correction.group),{status:'complete',receipts:2});
    assert.ok([...sources.values()].every(ref=>ref.rev===2));
    const revisedResponse=await fetch(endpoint.baseUrl+'/sessions/'+session.sessionId+'/recall',{method:'POST',
      headers:{Authorization:'Bearer '+endpoint.token,'Content-Type':'application/json','X-Companion-Tenant':'pilot'},
      body:JSON.stringify({lookup:{by_refs:[...sources.values()]},purpose:'direct_answer',limit:32})});
    assert.equal(revisedResponse.status,200);
    const revisedBody=await revisedResponse.json() as {hits:{evidence:{ref:{id:string}};text:string}[]};
    assert.equal([...sources.values()].map(ref=>revisedBody.hits.find(hit=>hit.evidence.ref.id===ref.id)?.text).join(''),revised);
    const read=journal.readLease(who.admission,session);assert.equal(read.current(),true);read.dispose();

    const short={...input,text:'Исправленная короткая реплика.'};
    const replacement=await journal.replace(endpoint,who.admission,session,correction.group,short);
    assert.throws(()=>journal.readLease(who.admission,session),MemoryUnavailable);
    await journal.flush(endpoint,who.admission,session,replacement.group);
    for(const prior of [job,correction]){
      assert.equal((await journal.status(who.admission,session,prior.group)).status,'revoked');
    }
    assert.equal((await journal.replace(endpoint,who.admission,session,correction.group,short)).status,'complete');
    assert.equal(revocations.length,1);
    for(const part of prepareMemoryInput(input))
      await assert.rejects(appendMemoryInput(endpoint,who.admission,session,part),MemoryUnavailable);

    // Drop both responses after PostgreSQL commits. No service reference ever reached the journal.
    const orphan={...input,sourceId:'lost',turnId:'lost'};
    const lost=await journal.reserve(who.admission,session,orphan);
    lose=true;
    await assert.rejects(journal.flush(endpoint,who.admission,session,lost.group),MemoryUnavailable);
    assert.equal((await journal.status(who.admission,session,lost.group)).receipts,0);
    who.controller.abort();
    await journal.close();journal=await MemoryJournal.open(dir);
    const fresh=identity().admission;fresh.scope.revision='renewed';
    const current=await openMemorySession(endpoint,fresh,selected,intention);
    const neighbor=await openMemorySession(endpoint,fresh,contact('next-'+Date.now()),'next-'+Date.now());
    await assert.rejects(journal.revoke(endpoint,fresh,neighbor,lost.group),MemoryUnavailable);
    assert.equal(revocations.length,1);
    loseRevoke=true;
    await assert.rejects(journal.revoke(endpoint,fresh,current,lost.group),MemoryUnavailable);
    assert.equal(revocations.length,2);
    await journal.close();journal=await MemoryJournal.open(dir);
    assert.deepEqual(await journal.unresolved(fresh,current),[lost.group]);
    assert.throws(()=>journal.readLease(fresh,neighbor),MemoryUnavailable);
    await journal.revoke(endpoint,fresh,current,lost.group);
    assert.equal(revocations.length,3);assert.equal(revocations[1],revocations[2]);
    assert.deepEqual(await journal.unresolved(fresh,current),[]);
    for(const part of prepareMemoryInput(orphan))
      await assert.rejects(appendMemoryInput(endpoint,fresh,current,part),MemoryUnavailable);
    const clean=journal.readLease(fresh,neighbor);assert.ok(clean.current());clean.dispose();
  }finally{
    await journal.close();proxy.closeAllConnections();
    await new Promise<void>((resolve,reject)=>proxy.close(error=>error?reject(error):resolve()));
  }
});

test('process loss after a committed revoke leaves a recoverable intent without an input payload',
  {timeout:10_000},async()=>{
    const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-crash-'));
    const a=identity().admission,selected=contact('crash');
    const session=await openMemorySession(fx.endpoint,a,selected,'open');
    let journal=await MemoryJournal.open(dir);
    const input=turn('private phrase that must be erased');
    const job=await journal.reserve(a,session,input);
    await journal.flush(fx.endpoint,a,session,job.group);
    await journal.close();
    try{
      // Kill only our test process, after the HTTP response but before the journal records it.
      const script=`
        import {MemoryJournal} from '${new URL('../src/memory-journal.ts',import.meta.url).href}';
        import {openMemorySession} from '${new URL('../src/memory-client.ts',import.meta.url).href}';
        import {fixtureEndpoint} from '${new URL('./integration-test-credentials.ts',import.meta.url).href}';
        const admission={scope:${JSON.stringify(a.scope)},signal:new AbortController().signal,current:()=>true};
        const endpoint=fixtureEndpoint(${JSON.stringify(fx.endpoint.baseUrl)},['memory'],${JSON.stringify(token)});
        const session=await openMemorySession(endpoint,admission,${JSON.stringify(selected)},'open');
        const journal=await MemoryJournal.open(${JSON.stringify(dir)});
        const request=globalThis.fetch;
        globalThis.fetch=async(...args)=>{
          const response=await request(...args);
          if(response.ok&&String(args[0]).endsWith('/event-revocations'))process.kill(process.pid,'SIGKILL');
          return response;
        };
        try{await journal.revoke(endpoint,admission,session,${JSON.stringify(job.group)});}
        finally{await journal.close();}
      `;
      const child=spawn(process.execPath,['--import','tsx','--input-type=module','-e',script],{stdio:'ignore',timeout:5000});
      assert.deepEqual(await once(child,'exit'),[null,'SIGKILL']);
      journal=await MemoryJournal.open(dir);
      assert.throws(()=>journal.readLease(a,session),MemoryUnavailable);
      assert.deepEqual(await journal.unresolved(a,session),[job.group]);
      assert.ok(!(await readFile(join(dir,'journal.sqlite'))).includes(input.text));
      await journal.revoke(fx.endpoint,a,session,job.group);
      journal.readLease(a,session).dispose();
    }finally{await journal.close();await fx.close();}
  });

test('only the independent address can overlap new delivery and non-command input across calls',async()=>{
  const fx=await fixture(),dir=await mkdtemp(join(tmpdir(),'voice-address-'));
  const a=identity().admission,b=identity().admission;
  const first=await openMemorySession(fx.endpoint,a,contact('first'),'open-a');
  const second=await openMemorySession(fx.endpoint,b,contact('second'),'open-b');
  let journal=await MemoryJournal.open(dir);
  const read=()=>journal.preferences(fx.endpoint,b,second,'call-two',2,b.signal,'address');
  try{
    const before=await read();
    const command=journal.reserve(a,first,turn('Обращайся ко мне на вы.'));
    assert.equal(before.current(),false);
    before.dispose();
    const {group}=await command;
    const delivery=await journal.reserveDelivery(a,first,'call-one','app',{turnId:1,modality:'voice',
      answer:{text:'Хорошо.',shown:7,played:7}});
    await assert.rejects(read(),MemoryUnavailable);
    await journal.flush(fx.endpoint,a,first,group);
    const during=await read();
    assert.equal(during.address,'formal');
    await journal.reserve(a,first,{...turn('Продолжай.'),sourceId:'next',turnId:'two'});
    assert.equal(during.current(),true);
    assert.throws(()=>journal.readLease(b,second),MemoryUnavailable);
    await assert.rejects(journal.preferences(fx.endpoint,b,second,'call-two',2,b.signal,'context'),MemoryUnavailable);
    fx.fail();
    await assert.rejects(journal.flush(fx.endpoint,a,first,delivery.group),MemoryUnavailable);
    assert.equal(during.current(),false);during.dispose();
    await assert.rejects(read(),MemoryUnavailable);
    await journal.close();
    journal=await MemoryJournal.open(dir);
    await assert.rejects(read(),MemoryUnavailable);
    for(const job of await journal.pending(a,first))await journal.flush(fx.endpoint,a,first,job.group);
    const clean=await read();
    const revoking=journal.revoke(fx.endpoint,a,first,group);
    assert.equal(clean.current(),false);clean.dispose();
    await revoking;
    const long=await journal.reserve(a,first,{...turn('a'.repeat(16001)),sourceId:'split'});
    await assert.rejects(read(),MemoryUnavailable);
    await journal.flush(fx.endpoint,a,first,long.group);
    (await read()).dispose();
  }finally{await journal.close();await fx.close();}
});
