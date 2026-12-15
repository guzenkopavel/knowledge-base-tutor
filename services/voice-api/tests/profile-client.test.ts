import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import test from 'node:test';
import { readAgentProfile, readUserProfile, ProfileUnavailable } from '../src/profile-client.ts';
import { loadProject } from '../src/project.ts';
import { readConfig } from '../src/config.ts';
import type { ProductAdmission } from '../src/product-access.ts';
import { fixtureEndpoint } from './integration-test-credentials.ts';

const token='temporary-voice-integration-fixture-token';
function admission(overrides:Partial<ProductAdmission['scope']>={}) {
  const controller=new AbortController();let active=true;
  const result:ProductAdmission={signal:controller.signal,current:()=>active&&!controller.signal.aborted,
    scope:{applicationId:'voice-pilot',tenantId:'pilot',recipientId:'device',subjectId:'alice',contactId:'contact',
      channelId:'web',audience:['device'],personaIds:['liora','tatiana'],actions:['call'],revision:'one',
      expiresAt:Date.now()+60_000,...overrides}};
  return {result,controller,revoke:()=>{active=false;controller.abort();}};
}
const profileScope={characterId:'anna',relationId:'relation-anna',channelId:'web',audience:'private' as const,sceneId:null,branchId:'main'};
const selection={characterId:'anna',baseRevision:1};
const endpoint=(baseUrl:string)=>fixtureEndpoint(baseUrl,['agent-profile','user-profile'],token);

test('profile requests fail closed across application, audience, versions and cancellation',async t=>{
  const requests:string[]=[];let release:()=>void=()=>{};
  const waiting=new Promise<void>(resolve=>{release=resolve;});
  let delayed:()=>void=()=>{};const delayedRequest=new Promise<void>(resolve=>{delayed=resolve;});
  const server=createServer(async(req,res)=>{
    requests.push(req.url??'');
    assert.equal(req.headers['x-companion-tenant'],'pilot');
    assert.equal(req.headers['x-companion-user'],'alice');
    if(req.url?.includes('/users/')){
      delayed();await waiting;
      res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({profile_version:1,profile_snapshot:'s',
        dictionary_revision:1,expires_at:new Date(Date.now()+60_000).toISOString(),features:[],next_cursor:null}));return;
    }
    res.writeHead(200,{'content-type':'application/json'});
    res.end(JSON.stringify(req.url?.includes('/versions/')?{persona_id:'anna',revision:1,visibility:'tenant'}:
      {persona_id:'anna',base_revision:1,variant_id:null,variant_revision:null,card:{profession:'companion',tone:{address:'formal'}}}));
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>new Promise<void>(resolve=>server.close(()=>resolve())));
  t.after(()=>release());
  const address=server.address();assert.ok(address&&typeof address==='object');
  const cfg=endpoint('http://127.0.0.1:'+address.port+'/v1');
  const active=admission();
  const card=await readAgentProfile(cfg,active.result,selection,'private');
  assert.equal(card.tone.address,'formal');
  assert.equal(card.profession,'companion');
  assert.equal(requests.length,2);
  await assert.rejects(readAgentProfile({...cfg,applicationId:'other'},active.result,selection,'private'),ProfileUnavailable);
  const anotherApp=admission({applicationId:'other'});
  await assert.rejects(readAgentProfile({...cfg,applicationId:'other'},anotherApp.result,selection,'private'),ProfileUnavailable);
  await assert.rejects(readUserProfile({...cfg,applicationId:'other'},anotherApp.result,profileScope),ProfileUnavailable);
  await assert.rejects(readAgentProfile({...cfg,token:'incorrect-token'},active.result,selection,'private'),ProfileUnavailable);
  await assert.rejects(readAgentProfile(cfg,admission({expiresAt:Date.now()-1}).result,selection,'private'),ProfileUnavailable);
  await assert.rejects(readAgentProfile({...cfg,baseUrl:'http://example.test/v1'},active.result,selection,'private'),ProfileUnavailable);
  const group=admission({audience:['device','guest']});
  await assert.rejects(readAgentProfile(cfg,group.result,{...selection,variantId:'mine',variantRevision:1},'group'),ProfileUnavailable);
  await assert.rejects(readAgentProfile(cfg,group.result,selection,'private'),ProfileUnavailable);
  await assert.rejects(readUserProfile(cfg,active.result,{...profileScope,channelId:'other'}),ProfileUnavailable);
  assert.equal(requests.length,2,'rejected scopes must not reach a profile service');
  const pending=readUserProfile(cfg,active.result,profileScope);
  await delayedRequest;active.revoke();release();
  await assert.rejects(pending,ProfileUnavailable);
});

const fixturePath=process.env.VOICE_PROFILE_LIVE_FIXTURE;
test('isolated actual Agent Profile and User Profile enforce character, version and recipient scope',
  {skip:!fixturePath,timeout:15_000},async()=>{
  const fixture=JSON.parse(await readFile(fixturePath!,'utf8')) as {ports:Record<string,number>};
  const agent=endpoint(`http://127.0.0.1:${fixture.ports['agent-profile']}/v1`);
  const user=endpoint(`http://127.0.0.1:${fixture.ports['user-profile']}/v1`);
  const a=admission();
  const foreign=admission({applicationId:'other'});
  await assert.rejects(readAgentProfile({...agent,applicationId:'other'},foreign.result,selection,'private'),ProfileUnavailable);
  const projectFile=decodeURIComponent(new URL('../../../projects/voice-integration-pilot/project.json',import.meta.url).pathname);
  const project=loadProject(readConfig({VOICE_PROJECT_CONFIG:projectFile}));
  assert.equal(project.characterIds.get('liora'),'anna');
  assert.equal(project.characterIds.get('tatiana'),'anna');
  const liora=await readAgentProfile(agent,a.result,{characterId:project.characterIds.get('liora')!,baseRevision:1},'private');
  const tatiana=await readAgentProfile(agent,a.result,{characterId:project.characterIds.get('tatiana')!,baseRevision:1},'private');
  assert.deepEqual(tatiana,liora);
  assert.equal(liora.tone.address,'familiar');
  const personal=await readAgentProfile(agent,a.result,{...selection,variantId:'mine',variantRevision:1},'private');
  assert.equal(personal.tone.address,'formal');
  await assert.rejects(readAgentProfile(agent,a.result,{...selection,baseRevision:999},'private'),ProfileUnavailable);
  await assert.rejects(readAgentProfile(agent,a.result,{...selection,variantId:'mine',variantRevision:999},'private'),ProfileUnavailable);
  const group=admission({audience:['device','guest']});
  await assert.rejects(readAgentProfile(agent,group.result,{...selection,variantId:'mine',variantRevision:1},'group'),ProfileUnavailable);
  const userProfile=await readUserProfile(user,a.result,profileScope);
  assert.ok(userProfile.features.some(f=>f.field==='human.length'&&f.value==='compact'));
  assert.equal((await readUserProfile(user,a.result,profileScope,userProfile)).snapshot,userProfile.snapshot);
  await assert.rejects(readUserProfile(user,a.result,{...profileScope,characterId:'other'},userProfile),ProfileUnavailable);
  const otherContact=admission({contactId:'another-contact'});
  await assert.rejects(readUserProfile(user,otherContact.result,profileScope,userProfile),ProfileUnavailable);
  const otherTenant=admission({tenantId:'elsewhere'});
  await assert.rejects(readUserProfile(user,otherTenant.result,profileScope),ProfileUnavailable);
  // Change a dummy owner's policy through its real API and put it back even if
  // the assertions fail. A once-allowed snapshot must stop being usable.
  const headers={Authorization:'Bearer '+token,'Content-Type':'application/json','X-Expected-App':'voice-pilot',
    'X-Expected-Tenant':'pilot','X-Companion-Tenant':'pilot','X-Companion-User':'alice'};
  const accessUrl=user.baseUrl+'/users/alice/access';
  const initial=await (await fetch(accessUrl,{headers})).json() as {profile_version:number;access:unknown};
  const change=async(body:unknown)=>fetch(accessUrl,{method:'PUT',headers:{...headers,'Idempotency-Key':randomUUID()},body:JSON.stringify(body)});
  const denied=await change({expected_profile_version:initial.profile_version,access:{readers:{mode:'allowlist',personas:[]},
    allow_group:false,excluded_fields:[]}});
  assert.equal(denied.status,200);
  const changed=await denied.json() as {profile_version:number};
  try {
    await assert.rejects(readUserProfile(user,a.result,profileScope,userProfile),ProfileUnavailable);
    assert.ok(!(await readUserProfile(user,a.result,profileScope)).features.some(f=>f.field==='human.length'));
  } finally {
    const restored=await change({expected_profile_version:changed.profile_version,access:initial.access});
    assert.equal(restored.status,200);
  }
  // A real claim revocation must also invalidate an already-issued projection.
  const afterRestore=await (await fetch(accessUrl,{headers})).json() as {profile_version:number};
  const claimsUrl=user.baseUrl+'/users/alice/claims';
  const created=await fetch(claimsUrl,{method:'POST',headers:{...headers,'Idempotency-Key':randomUUID()},
    body:JSON.stringify({expected_profile_version:afterRestore.profile_version,input:{fact:{field:'music.instrument',
      value:'test-viola',kind:'stated_fact'},basis:{type:'setting',form_id:'form-'+randomUUID()}}})});
  assert.equal(created.status,201);
  const claim=await created.json() as {claim_id:string;revision:number;profile_version:number};
  let saved:Awaited<ReturnType<typeof readUserProfile>>|undefined;
  try {
    saved=await readUserProfile(user,a.result,profileScope);
    assert.ok(saved.features.some(f=>f.field==='music.instrument'&&f.value==='test-viola'));
  } finally {
    const forgotten=await fetch(claimsUrl+'/'+encodeURIComponent(claim.claim_id)+'/changes',{
      method:'POST',headers:{...headers,'Idempotency-Key':randomUUID()},
      body:JSON.stringify({action:'forget',expected_profile_version:claim.profile_version,expected_revision:claim.revision})});
    assert.equal(forgotten.status,200);
  }
  assert.ok(saved);
  await assert.rejects(readUserProfile(user,a.result,profileScope,saved),ProfileUnavailable);
  assert.ok(!(await readUserProfile(user,a.result,profileScope)).features.some(f=>f.field==='music.instrument'&&f.value==='test-viola'));
});
