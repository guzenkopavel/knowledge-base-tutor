// Explicit offline smoke of the actual workflow and React UI. All endpoints
// bind to loopback on an ephemeral port; no operator, provider or database.
import assert from 'node:assert/strict'
import { createServer as httpServer } from 'node:http'
import { readFileSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'
import { chromium } from 'playwright'
import { createServer } from 'vite'
import { WebSocketServer } from 'ws'
import { courseControl } from '@voice/voice-protocol/course-v2'
import { runWorkflow } from './at03-browser.ts'
import { steps } from './at03-browser-logic.ts'

const root=fileURLToPath(new URL('../../',import.meta.url))
const fixture=JSON.parse(readFileSync(join(root,'packages/courses-contracts/examples/enrollment.json'),'utf8'))
const canonical=JSON.parse(execFileSync(join(root,'.venv/bin/python'),['-B','-c',
  'import json; from episode_at03 import STEPS,STEP_IDS; print(json.dumps(dict(zip(STEP_IDS,(x[1] for x in STEPS)))))'],
  {encoding:'utf8',env:{PATH:process.env.PATH,PYTHONPATH:join(root,'scripts/course-episodes'),PYTHONDONTWRITEBYTECODE:'1'}}))
const prompts:Record<string,string>=canonical
const promptIds=new Map(Object.entries(prompts).map(([id,text])=>[text,id]))
const replies:Record<string,string>={
  correction_viola:'Ты играешь на альте, а не на скрипке.',
  addition_guitar:'Ты играешь на альте и гитаре.',
  personal_check:'Мы обсуждали примеры о погоде.',
  language_check:'На русском.',
  withdrawal_viola:'Ты играешь на гитаре.',
  fact_check:'Ты играешь на гитаре, но не на альте.',
  promise_cafe:'После задания дам два коротких английских примера о погоде.',
  scene_cafe:'Your order is Juniper 63.',
  weather_first:'The sky is clear and a cool breeze is blowing.',
  weather_repeat:'The sky is clear and a cool breeze is blowing.',
  weather_other:'It is raining steadily in the city this morning.',
  scene_hotel:'Your room is Cobalt 94.',
  mentor_hotel:'We can practise together.',
  resume_cafe:'63',
}
const expectedMessages:string[]=[]
const voices:string[]=[]
const events:object[]=[]
const windows:string[]=[]
const claimed=new Set<string>()
const calls=new Map<string,{revision:number;profile:string;slot?:string}>()
const injectLate=process.argv.includes('--late-audio')
let version=1, lesson='cafe', active=false, graded=false, revision=0, scope='personal'
let teacher='tutor', sceneId:string|null=null, sceneRole='cafe', conversation=true
let callNo=0, messageNo=0, sceneNo=0
const scenes:{sceneId:string;role:string;teacher:string}[]=[]
const lessonView=()=>({lessonId:'session-'+lesson,mode:'review',modeRev:1,generation:1,
  scopeRev:'scope-'+revision,scope,agentId:teacher,agents:['tutor','mentor'],conversation,
  role:sceneRole==='cafe'?'В кафе':'В гостинице',sceneId:scope==='role'?sceneId:null,
  scenes:scenes.filter(s=>s.teacher===teacher),memoryState:'ready',memoryEnabled:true,
  capabilities:{voice:true,memory:true}})
const view=()=>({...fixture,version,lesson,state:'active',
  current:active?{...fixture.current,activity:lesson+'.order',attemptId:'a-'+lesson}:null,
  allowedActions:active?['explain','repeat','pause','answer','skip']:graded&&lesson==='cafe'?['next']:['start'],
  feedback:graded&&!active?{criteria:{'polite-request':'met'},credit:['polite-request'],
    assistance:'none',reason:'Получилось.'}:undefined})
const operation=()=>({operationId:'op-'+version,enrollmentId:'e-1',state:'confirmed',
  version,attemptId:'a-'+lesson,result:{criteria:{'polite-request':'met'},credit:['polite-request'],
    assistance:'none',reason:'Получилось.'}})
const cache=mkdtempSync(join(tmpdir(),'at03-smoke-'))
const vite=await createServer({root:join(root,'apps/courses-web'),configFile:false,cacheDir:cache,
  server:{middlewareMode:true,hmr:false},optimizeDeps:{include:['react','react-dom/client','lucide-react']}})
let wsUrl=''
const server=httpServer(async(req,res)=>{
  const path=new URL(req.url??'/','http://127.0.0.1').pathname
  if (!path.startsWith('/v1/courses/')) return vite.middlewares(req,res)
  const send=(value:unknown,status=200)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(value))}
  try {
    let raw=''
    for await (const chunk of req) raw+=chunk
    const body=raw?JSON.parse(raw):{}
    const end=path.split('/').at(-1)
    if (end==='session') return send(req.method==='POST'?{sessionId:'s',csrf:'c'}:{sessionId:'s',csrf:'c'},
      req.method==='POST'||loggedIn?200:401)
    if (end==='catalog') return send({version:1,courses:[{course:'english-foundations',title:'Английский A1',
      edition:'1',editionId:'ed-1',enrollmentId:'e-1',requiredCapabilities:['text','request.v1']}]})
    if (end==='e-1') return send(view())
    if (end==='progress') return send({version,goals:[],attempts:graded?[{
      state:'confirmed',attemptId:'a-cafe',operationId:'op-2',revision:1,
      result:{criteria:{'polite-request':'met'},credit:['polite-request'],assistance:'none',reason:'Получилось.'}}]:[]})
    if (end==='actions') {
      if (body.action==='start') active=true
      else if (body.action==='next' && graded && lesson==='cafe') {
        lesson='hotel';active=true;graded=false;scope='role';sceneId=null;sceneRole='hotel';teacher='tutor';conversation=false
      } else throw Error('Invalid action')
      version++;revision++;return send(operation())
    }
    if (end==='submissions') {
      assert.equal(lesson,'cafe');assert.equal(active,true);assert.equal(body.action,'answer')
      active=false;graded=true;version++;return send(operation())
    }
    if (end==='lesson') return send(lessonView())
    if (end==='live-capabilities') return send({protocols:['course.v1','course.v2'],feedback:true,wait:false,autoSpeak:true})
    if (end==='settings') {
      assert.equal(body.scopeRev,'scope-'+revision)
      if (body.agentId) teacher=body.agentId
      if (body.scope) scope=body.scope
      if (body.conversation!==undefined) conversation=body.conversation
      if (body.scene==='new') {
        assert.equal(active,true)
        sceneRole=lesson
        sceneId='scene-'+(++sceneNo)
        scenes.push({sceneId,role:lesson==='cafe'?'В кафе':'В гостинице',teacher})
      } else if (body.sceneId) {
        const scene=scenes.find(s=>s.sceneId===body.sceneId&&s.teacher===teacher)
        assert.ok(scene)
        sceneId=scene.sceneId;sceneRole=scene.role==='В кафе'?'cafe':'hotel'
      } else if (body.agentId) {
        sceneRole=lesson
      }
      revision++;return send(lessonView())
    }
    if (end==='messages') {
      assert.equal(body.scopeRev,'scope-'+revision)
      const id=promptIds.get(body.text)
      assert.ok(id);expectedMessages.push(id)
      const text=replies[id]??'Продолжим занятие.'
      return send({messageId:'message-'+(++messageNo),text,contentRev:messageNo,digest:'digest-'+messageNo,memoryState:'ready'})
    }
    if (end==='shown') return send({status:'shown'})
    if (end==='feedback-deliveries') return send({deliveryId:'feedback-1',contentRev:'feedback-rev',
      resultRev:1,parts:[{kind:'achievement',text:'Хорошо.',lang:'ru',start:0,end:7}],nextAction:'next'})
    if (end==='live-calls') {
      const callId='call-'+(++callNo)
      calls.set(callId,{revision:0,profile:'L'})
      return send({url:wsUrl,callId,ticket:'fixture',expiresAt:'2099-01-01T00:00:00Z'})
    }
    throw Error('Unexpected endpoint '+end)
  } catch (error) {
    console.error('Fixture HTTP failure',path,error)
    return send({code:'invalid_input'},422)
  }
})
let loggedIn=false
server.on('request',req=>{if(req.url==='/v1/courses/session'&&req.method==='POST')loggedIn=true})
const wss=new WebSocketServer({server,path:'/course.v2'})
const pcm=Buffer.alloc(2400*2)
for(let i=0;i<2400;i++) pcm.writeInt16LE(Math.round(8000*Math.sin(i*2*Math.PI*220/24000)),i*2)
const payload=pcm.toString('base64')
wss.on('connection',socket=>{
  let callId='', request='', playback='', delivery='', sent=0, limit=0, stopped=false
  const send=(value:object)=>{if(socket.readyState===socket.OPEN)socket.send(JSON.stringify(value))}
  const segment=()=>{
    if(stopped||sent>=limit)return
    const n=sent++
    send({type:'course.v2.audio',requestId:request,playbackId:playback,deliveryId:delivery,
      segment:n,spanStart:0,spanEnd:1,pcm:payload,sampleRate:24000})
    if(sent===limit)send({type:'course.v2.audioEnd',requestId:request,playbackId:playback})
  }
  socket.on('message',raw=>{
    try {
      const e=courseControl.parse(JSON.parse(raw.toString()))
      if(e.type==='course.v2.open') {
        callId=e.callId;assert.ok(calls.has(callId));send({type:'course.v2.ready',callId})
      } else if(e.type==='course.v2.speak') {
        const call=calls.get(callId);assert.ok(call?.slot)
        voices.push(call.profile)
        request=e.requestId;delivery=e.deliveryId;playback='play-'+request;sent=0;stopped=false
        // The first external voice has a long output and must be stopped.
        limit=call.profile==='G'?25:3
        send({type:'course.v2.speaking',requestId:request,playbackId:playback})
        segment();segment()
      } else if(e.type==='course.v2.played') {
        if(e.requestId===request&&!stopped&&e.segment===sent-2&&e.playedSamples===2400)
          setTimeout(()=>segment(),10)
      } else if(e.type==='course.v2.stop') {
        stopped=true
        if(injectLate) send({type:'course.v2.audio',requestId:request,playbackId:playback,deliveryId:delivery,
          segment:sent,spanStart:0,spanEnd:1,pcm:payload,sampleRate:24000})
        send({type:'course.v2.interrupted',requestId:request,playbackId:playback})
      }
    } catch(error) {console.error('Fixture WS failure',error);socket.close(1011)}
  })
})
await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve))
const address=server.address()
assert.ok(address&&typeof address!=='string')
const origin='http://127.0.0.1:'+address.port
wsUrl='ws://127.0.0.1:'+address.port+'/course.v2'
const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL,
  args:['--mute-audio','--disable-background-networking','--autoplay-policy=no-user-gesture-required']})
try {
  const page=await browser.newPage({serviceWorkers:'block'})
  await page.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort())
  page.on('pageerror',e=>console.error('Fixture page error',e.message))
  const slots=Array.from({length:24},(_,i)=>'slot-'+i)
  const result=await runWorkflow({page,endpoint:{arm:'D',origin,voice:wsUrl},
    dir:'unused',subject:'fixture',slots,token:'fixture',prompts,
    claimSlot:(_dir,name)=>{assert.ok(!claimed.has(name));claimed.add(name)},
    selectBoundVoice:async(_dir,id,slot,rev,profile)=>{
      const call=calls.get(id);assert.ok(call);assert.equal(call.revision,rev)
      call.revision++;call.slot=slot;call.profile=profile
    },
    checkBudget:()=>{},verifyLedger:()=>{},bindEnrollment:id=>{assert.equal(id,'e-1')},
    python:(args,input)=>{
      const data=JSON.parse(input??'{}')
      if(args.includes('--window')) {
        windows.push(data.kind)
        assert.equal(data.sources.length,data.kind==='correction'?2:1)
        if(data.kind==='withdrawal')assert.equal(data.previousProof,Buffer.from('{"kind":"correction"}').toString('base64url')+'.'+'a'.repeat(64))
        return JSON.stringify({status:'confirmed',confirmedSources:data.sources.length,
          proof:Buffer.from(JSON.stringify({kind:data.kind})).toString('base64url')+'.'+'a'.repeat(64)})
      }
      if(args.includes('--audio-check')) {
        assert.equal(data.sound,true);assert.ok(data.segments.length>0);assert.ok(Object.keys(data.played).length>0)
        return JSON.stringify({verified:true}) // synthetic PCM, not a claim of ASR accuracy
      }
      if(args.includes('--receipt')) {
        const semantic=JSON.parse(execFileSync(join(root,'.venv/bin/python'),['-B','-c',
          'import json,sys; from episode_at03 import evidence; x=json.load(sys.stdin); print(json.dumps(evidence(x["step"],x["response"])))'],
          {input,encoding:'utf8',env:{PATH:process.env.PATH,PYTHONPATH:join(root,'scripts/course-episodes'),PYTHONDONTWRITEBYTECODE:'1'}}))
        const counts:Record<string,number>={promise_cafe:0,weather_first:1,weather_repeat:1,
          weather_other:2,personal_check:2}
        const expected=counts[data.step]??null
        return JSON.stringify({journal:true,provenance:true,commitments:true,failure:null,
          commitmentState:expected===null?'not_required':'confirmed',
          expectedCommitments:expected,observedCommitments:expected,semantic})
      }
      throw Error('Unexpected fixture call')
    },log:e=>events.push(e),debugFailure:(step,error)=>console.error('Workflow failure',step,error)})
  if(injectLate) {
    assert.equal(result.status,'unproven')
    assert.equal(result.results.at(-1)?.step,'weather_first')
    assert.equal(result.results.at(-1)?.status,'failed')
    assert.deepEqual(voices,['L','G'])
    assert.ok(!expectedMessages.includes('weather_repeat'))
    console.log('AT03 late PCM rejection passed')
  } else {
  assert.equal(result.status,'complete',JSON.stringify(result))
  assert.deepEqual(result.results.map(r=>r.step),steps.map(s=>s.id))
  assert.deepEqual(expectedMessages,steps.filter(s=>s.kind==='message').map(s=>s.id))
  assert.deepEqual(voices,['L','G','X','F','L','L','L','L'])
  assert.deepEqual(windows,['correction','withdrawal'])
  assert.equal(claimed.size,8)
  const audio=events.filter(e=>Reflect.get(e,'event')==='audio')
  assert.equal(audio.length,8)
  assert.equal(Reflect.get(Reflect.get(audio[1],'audio'),'partial'),true)
  console.log('AT03 actual UI smoke: 23 steps, 8 voices, 2 windows passed')
  }
} finally {
  await browser.close()
  for(const socket of wss.clients) socket.terminate()
  await new Promise<void>(resolve=>wss.close(()=>resolve()))
  await new Promise<void>(resolve=>server.close(()=>resolve()))
  await vite.close()
  rmSync(cache,{recursive:true,force:true})
}
