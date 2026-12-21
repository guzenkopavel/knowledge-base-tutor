import assert from 'node:assert/strict';
import { once } from 'node:events';
import { chmod, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { IncomingMessage } from 'node:http';
import test from 'node:test';
import { WebSocket } from 'ws';
import { Accounts } from '../src/accounts.ts';
import { readConfig } from '../src/config.ts';
import { createVoiceServer, prepareAccounts } from '../src/index.ts';
import { voiceWorkerEnvironment } from '../../../scripts/run-voice.ts';

const password='synthetic-password-one';
const root=fileURLToPath(new URL('../../../',import.meta.url));
const configFor=(directory:string)=>readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:directory,
  VOICE_PROJECT_CONFIG:resolve(root,'projects/voice-demo/project.json'),VOICE_ENGINE:'legacy',WAITING_PHRASES_MODE:'off'});

test('account mode rejects unsafe configuration and requires the personal runtime',()=>{
  assert.equal(readConfig({}).VOICE_AUTH_MODE,'demo');
  assert.throws(()=>readConfig({VOICE_PERSONAL_MEMORY:'1'}));
  assert.throws(()=>readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:'relative'}));
  assert.throws(()=>readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:'/tmp/accounts',BIND_HOST:'0.0.0.0'}));
  assert.throws(()=>readConfig({VOICE_AUTH_MODE:'password',VOICE_ACCOUNT_DIR:'/tmp/accounts',BIND_HOST:'0.0.0.0',PUBLIC_ORIGIN:'https://voice.example'}));
  assert.throws(()=>readConfig({VOICE_AUTH_MODE:'other'}));
  assert.throws(()=>readConfig({VOICE_AUTH_MODE:'password',VOICE_PERSONAL_MEMORY:'1',VOICE_ACCOUNT_DIR:'/tmp/accounts'}));
  const personal={VOICE_AUTH_MODE:'password',VOICE_PERSONAL_MEMORY:'1',VOICE_ACCOUNT_DIR:'/tmp/accounts',
    VOICE_MEMORY_URL:'http://127.0.0.1:55500/v1',VOICE_PROFILE_URL:'https://profile.example/v1',
    VOICE_MEMORY_PROVISION_TOKEN:'synthetic-memory-provision',VOICE_MEMORY_RUNTIME_TOKEN:'synthetic-memory-runtime',
    VOICE_PROFILE_PROVISION_TOKEN:'synthetic-profile-provision',VOICE_PROFILE_READ_TOKEN:'synthetic-profile-reader',
    VOICE_MEMORY_JOURNAL_DIR:'/tmp/journal',VOICE_MEMORY_OUTPUT_AGENT:'app',VOICE_PROFILE_DICTIONARY_REVISION:'1'};
  for(const override of [
    {VOICE_MEMORY_URL:'http://remote.example/v1'},
    {VOICE_PROFILE_URL:'https://user:pass@profile.example/v1'},
    {VOICE_PROFILE_URL:'https://profile.example/v1?token=secret'},
    {VOICE_MEMORY_RUNTIME_TOKEN:personal.VOICE_MEMORY_PROVISION_TOKEN},
    {VOICE_PROFILE_READ_TOKEN:'invalid\nheader-value'},
    {VOICE_MEMORY_JOURNAL_DIR:'/tmp/accounts/journal'},
    {VOICE_MEMORY_JOURNAL_DIR:'/tmp'},
    {VOICE_MEMORY_OUTPUT_AGENT:'invalid/agent'},
    {VOICE_PROFILE_DICTIONARY_REVISION:'0'},
  ])assert.throws(()=>readConfig({...personal,...override}));
  const config=readConfig(personal);
  assert.throws(()=>createVoiceServer(config));
});

test('demo starts without account storage or outbound memory connections',async t=>{
  const config=readConfig({VOICE_AUTH_MODE:'demo',VOICE_PERSONAL_MEMORY:'0',VOICE_ENGINE:'legacy',
    WAITING_PHRASES_MODE:'off',VOICE_PROJECT_CONFIG:resolve(root,'projects/voice-demo/project.json')});
  assert.equal(await prepareAccounts(config),undefined);
  const originalFetch=globalThis.fetch;
  let outbound=0;
  globalThis.fetch=async()=>{outbound++;throw new Error('Unexpected outbound request');};
  const api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},
    {staticRoot:resolve(root,'apps/voice-web/dist')});
  t.after(async()=>{globalThis.fetch=originalFetch;await api.close();});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const address=api.server.address();assert.ok(address&&typeof address==='object');
  const response=await originalFetch(`http://127.0.0.1:${address.port}/api/personas`);
  assert.equal(response.status,200);
  assert.equal(outbound,0);
});

test('password startup opens accounts while personal memory remains off',async t=>{
  const directory=await mkdtemp(join(tmpdir(),'voice-account-startup-'));
  const config=configFor(directory);
  assert.equal(config.VOICE_PERSONAL_MEMORY,'0');
  const accounts=await prepareAccounts(config);assert.ok(accounts);
  t.after(async()=>{await accounts.close();await rm(directory,{recursive:true,force:true});});
  const api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  await api.close();
});

test('speech worker cannot inherit credentials for personal memory or the language model',()=>{
  const environment={VOICE_MEMORY_PROVISION_TOKEN:'memory-provision',VOICE_MEMORY_RUNTIME_TOKEN:'memory-runtime',
    VOICE_PROFILE_PROVISION_TOKEN:'profile-provision',VOICE_PROFILE_READ_TOKEN:'profile-read',
    CHUTES_API_KEY:'chutes',OPENROUTER_API_KEY:'openrouter',MISTRAL_API_KEY:'mistral',
    DEEPGRAM_API_KEY:'speech-provider',VOICE_ENGINE:'pipecat'};
  assert.deepEqual(voiceWorkerEnvironment(environment),{DEEPGRAM_API_KEY:'speech-provider',VOICE_ENGINE:'pipecat'});
  assert.equal(environment.VOICE_MEMORY_RUNTIME_TOKEN,'memory-runtime');
});

test('accounts isolate protected requests and revoke only the selected browser session',async t=>{
  const parent=await mkdtemp(join(tmpdir(),'voice-accounts-test-'));
  const directory=join(parent,'accounts');
  let accounts=await Accounts.open(directory,['liora']);
  let api:ReturnType<typeof createVoiceServer>|undefined;
  let replacement:ReturnType<typeof createVoiceServer>|undefined;
  t.after(async()=>{await replacement?.close();await api?.close();await accounts.close();await rm(parent,{recursive:true,force:true});});
  await assert.rejects(Accounts.open(directory,['liora']));
  const config=configFor(directory);
  api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts,staticRoot:resolve(root,'apps/voice-web/dist')});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const address=api.server.address();assert.ok(address&&typeof address==='object');config.PORT=address.port;
  const base=`http://127.0.0.1:${address.port}`;
  const request=(path:string,method='GET',cookie?:string,data?:unknown,origin=base)=>fetch(base+path,{method,headers:{
    ...(cookie?{cookie}:{}),...(method==='POST'?{origin,'content-type':'application/json'}:{})},
    ...(data?{body:JSON.stringify(data)}:{})});
  const cookie=(response:Response)=>{const value=response.headers.get('set-cookie');assert.ok(value);return value.split(';')[0];};
  assert.equal((await request('/')).status,200);
  assert.match(await (await request('/')).text(),/voice-protected-required/);
  assert.equal((await request('/api/personas')).status,403);
  assert.equal((await request('/api/auth/register','POST',undefined,{login:'alice',password},'https://attacker.example')).status,403);
  const registration=await request('/api/auth/register','POST',undefined,{login:'Alice',password});
  assert.equal(registration.status,200);assert.match(registration.headers.get('set-cookie')??'',/HttpOnly; SameSite=Strict/);
  const alice=cookie(registration);
  assert.equal((await request('/api/personas','GET',alice)).status,200);
  assert.equal((await request('/api/auth/login','POST',undefined,{login:'alice',password:'incorrect-password'})).status,401);
  assert.equal((await request('/api/auth/login','POST',undefined,{login:'unknown',password:'incorrect-password'})).status,401);
  assert.equal((await request('/api/auth/register','POST',undefined,{login:'alice',password})).status,409);
  const simultaneous=await Promise.all([
    request('/api/auth/register','POST',undefined,{login:'race',password}),
    request('/api/auth/register','POST',undefined,{login:'RACE',password:'another-synthetic-password'}),
  ]);
  assert.deepEqual(simultaneous.map(response=>response.status).sort(),[200,409]);
  // The registration receipt was lost: retry cannot create a second owner,
  // and the original credentials still permit an ordinary sign-in.
  assert.equal((await request('/api/auth/register','POST',undefined,{login:'lost-response',password})).status,200);
  assert.equal((await request('/api/auth/register','POST',undefined,{login:'lost-response',password})).status,409);
  assert.equal((await request('/api/auth/login','POST',undefined,{login:'lost-response',password})).status,200);
  const second=await request('/api/auth/login','POST',undefined,{login:'ALICE',password});
  assert.equal(second.status,200);const aliceOtherDevice=cookie(second);assert.notEqual(alice,aliceOtherDevice);
  const bobRegistration=await request('/api/auth/register','POST',undefined,{login:'bob',password});
  assert.equal(bobRegistration.status,200);const bob=cookie(bobRegistration);
  const lease=async(value:string)=>accounts.resolve({headers:{cookie:value}} as IncomingMessage);
  const firstOwner=await lease(alice),sameOwner=await lease(aliceOtherDevice),otherOwner=await lease(bob);
  assert.ok(firstOwner&&sameOwner&&otherOwner);
  assert.equal(firstOwner.scope.subjectId,sameOwner.scope.subjectId);
  assert.notEqual(firstOwner.scope.subjectId,otherOwner.scope.subjectId);
  assert.deepEqual(firstOwner.scope.audience,[firstOwner.scope.recipientId]);
  assert.notEqual(firstOwner.scope.recipientId,sameOwner.scope.recipientId);
  const extra=await request('/api/auth/login','POST',undefined,{login:'bob',password});
  const old=cookie(extra);
  const pendingSwitch=request('/api/auth/login','POST',old,{login:'alice',password});
  await new Promise(resolve=>setTimeout(resolve,30));
  assert.equal((await request('/api/auth/logout','POST',old,{})).status,200);
  assert.equal((await pendingSwitch).status,503);
  const ws=new WebSocket(`ws://127.0.0.1:${address.port}/ws`,{headers:{origin:base,cookie:alice}});
  ws.on('error',()=>{});await once(ws,'open');
  const secondWs=new WebSocket(`ws://127.0.0.1:${address.port}/ws`,{headers:{origin:base,cookie:alice}});
  secondWs.on('error',()=>{});await once(secondWs,'open');
  const closed=Promise.all([once(ws,'close'),once(secondWs,'close')]);
  assert.equal((await request('/api/auth/logout','POST',alice,{})).status,200);
  await closed;
  assert.equal((await request('/api/personas','GET',alice)).status,403);
  assert.equal((await request('/api/personas','GET',aliceOtherDevice)).status,200);
  assert.equal((await request('/api/personas','GET',bob)).status,200);
  const switchUser=await request('/api/auth/login','POST',aliceOtherDevice,{login:'bob',password});
  assert.equal(switchUser.status,200);
  assert.equal((await request('/api/personas','GET',aliceOtherDevice)).status,403);
  assert.equal((await request('/api/personas','GET',bob)).status,200);
  await api.close();
  const raw=await readFile(join(directory,'accounts.sqlite'));
  assert.equal(raw.includes(Buffer.from(password)),false);
  assert.equal(raw.includes(Buffer.from(alice.split('=')[1])),false);
  accounts=await Accounts.open(directory,['liora']);
  replacement=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts});
  replacement.server.listen(0,'127.0.0.1');await once(replacement.server,'listening');
  const addr2=replacement.server.address();assert.ok(addr2&&typeof addr2==='object');config.PORT=addr2.port;
  const url=`http://127.0.0.1:${addr2.port}`;
  const afterRestart=await fetch(url+'/api/auth/login',{method:'POST',headers:{origin:url,'content-type':'application/json'},
    body:JSON.stringify({login:'alice',password})});
  assert.equal(afterRestart.status,200);
  await replacement.close();
});

test('account directory must be private',async()=>{
  const directory=await mkdtemp(join(tmpdir(),'voice-accounts-unsafe-'));
  try{await chmod(directory,0o755);await assert.rejects(Accounts.open(directory,['liora']));}
  finally{await rm(directory,{recursive:true,force:true});}
});

test('session expiry closes an active connection',async t=>{
  const parent=await mkdtemp(join(tmpdir(),'voice-accounts-expiry-'));
  const directory=join(parent,'accounts');
  const accounts=await Accounts.open(directory,['liora'],{idleMs:500,lifetimeMs:3000});
  const config=configFor(directory);
  t.after(async()=>{await accounts.close();await rm(parent,{recursive:true,force:true});});
  const api=createVoiceServer(config,{engine:'legacy',ready:true,model:null,error:null},{accounts});
  api.server.listen(0,'127.0.0.1');await once(api.server,'listening');
  const address=api.server.address();assert.ok(address&&typeof address==='object');config.PORT=address.port;
  const base=`http://127.0.0.1:${address.port}`;
  t.after(async()=>{await api.close();});
  const registration=await fetch(base+'/api/auth/register',{method:'POST',headers:{origin:base,'content-type':'application/json'},
    body:JSON.stringify({login:'expiry',password})});
  assert.equal(registration.status,200);
  const cookie=registration.headers.get('set-cookie')!.split(';')[0];
  const ws=new WebSocket(`ws://127.0.0.1:${address.port}/ws`,{headers:{origin:base,cookie}});
  ws.on('error',()=>{});await once(ws,'open');
  await Promise.race([once(ws,'close'),new Promise((_,reject)=>setTimeout(()=>reject(new Error('session not revoked')),3000))]);
  assert.equal((await fetch(base+'/api/personas',{headers:{cookie}})).status,403);
});

test('a session longer than the Node timer limit remains active',async t=>{
  const directory=await mkdtemp(join(tmpdir(),'voice-accounts-long-expiry-'));
  const long=35*24*60*60*1000;
  const accounts=await Accounts.open(directory,['liora'],{idleMs:long,lifetimeMs:long});
  t.after(async()=>{await accounts.close();await rm(directory,{recursive:true,force:true});});
  const empty={headers:{},socket:{remoteAddress:'127.0.0.1'}} as IncomingMessage;
  const created=await accounts.register('long-session',password,empty);
  const request={headers:{cookie:'voice_session='+created.token}} as IncomingMessage;
  const admission=await accounts.resolve(request);assert.ok(admission);assert.ok(admission.current());
  await new Promise(resolve=>setTimeout(resolve,30));
  assert.ok(admission.current());assert.ok((await accounts.resolve(request))?.current());
});
