/** Guarded AT-03 browser companion. Importing this module never starts a run. */
import { chromium, type Page, type WebSocketRoute } from 'playwright'
import { execFileSync } from 'node:child_process'
import { DatabaseSync } from 'node:sqlite'
import { closeSync, fsyncSync, lstatSync, openSync, readFileSync, realpathSync, writeSync } from 'node:fs'
import { delimiter, join } from 'node:path'
import { homedir } from 'node:os'
import { fileURLToPath, pathToFileURL } from 'node:url'
import type { Trace } from '../../apps/courses-web/tests/live-timing.ts'
import { latencyEndpoint } from '../../apps/courses-web/tests/live-latency.ts'
import { selectVoice } from '../../apps/courses-web/tests/tts-operator.ts'
import { admit, Playback, slotsFrom, voiceSlot,
  type Limit, type Profile, type Tariff } from '../../apps/courses-web/tests/latency-memory-voice-logic.ts'
import { spokenPhrases } from '../../services/voice-api/src/course-live.ts'
import { steps, boundaryToken, exampleMatches, matchesScheduledPrefix, runSteps, safeReceipt, weatherLine, type Step, type Outcome } from './at03-browser-logic.ts'
import { partialCapture } from './at03-partial-capture.ts'

declare global {
  interface Window { liveTrace:Trace; armTrace:(kind?:string, pattern?:string)=>void }
}
const root=fileURLToPath(new URL('../../',import.meta.url))
const tests=join(root,'apps/courses-web/tests')
const cli=join(root,'scripts/course-episodes/episode_at03.py')
const click=(p:Page,name:string)=>p.getByRole('button',{name,exact:true}).click()
function python(args:string[], input='') {
  const audio=args.includes('--audio-check')
  return execFileSync(join(root,audio?'services/voice-input/.venv/bin/python':'.venv/bin/python'),
    audio?[join(root,'scripts/course-pilot/latency_voice_check.py'),...args]:[cli,...args],{
      cwd:root,input,encoding:'utf8',stdio:['pipe','pipe','pipe'],maxBuffer:32*1024*1024,
      timeout:args.includes('--window')?2000000:120000,
      env:{...process.env,HF_HUB_OFFLINE:'1',TRANSFORMERS_OFFLINE:'1',
        PYTHONPATH:[root,join(homedir(),'.local/share/persea-tts-pilot/ll5/pydeps')].join(delimiter)},
    }).trim()
}
function claim(dir:string,name:string) {
  const fd=openSync(join(dir,name),'wx',0o600)
  try { fsyncSync(fd) } finally { closeSync(fd) }
  const parent=openSync(dir,'r')
  try { fsyncSync(parent) } finally { closeSync(parent) }
}
function privateDirectory(path:string) {
  const st=lstatSync(path)
  if (!st.isDirectory() || st.uid!==process.getuid?.() || (st.mode&0o777)!==0o700 || realpathSync(path)!==path)
    throw Error('Invalid private directory')
}
type Evidence = {journal:boolean;provenance:boolean;commitments:boolean;expectedCommitments:number|null;
  observedCommitments:number|null;commitmentState:string;failure:string|null;semantic?:{status:string;reasons:string[]}}
type Setting = {scope:string;agentId:string;lessonId:string;sceneId?:string;role?:string}
type Active={socket:WebSocketRoute;server:WebSocketRoute;id:string;revision:number;slot:string;profile:Profile;closed?:boolean;boundEpoch?:number;binding?:Promise<void>}
type View={lesson:string;current?:{activity:string}|null;pendingOperation?:unknown;allowedActions:string[];feedback?:unknown}
type Receipt={messageId:string;text:string;memoryState:string}

function voiceBudget(dir:string, profile:'G'|'X'|'F',text:string) {
  const cfg=JSON.parse(readFileSync(join(dir,'pilot.json'),'utf8')) as {
    total:number;requests:number;profiles:Record<string,Tariff>}
  const caps=JSON.parse(process.env.COURSES_DIALOGUE_VOICE_CAPS??'{}') as Record<string,Limit>
  const db=new DatabaseSync(join(dir,'cost.sqlite'),{readOnly:true})
  try {
    const window=db.prepare('SELECT * FROM billing_window ORDER BY seq DESC LIMIT 1').get()
    const row=db.prepare("SELECT count(*) AS calls,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent' AND route=?").get(profile)!
    const tail=window
      ? db.prepare("SELECT count(*) AS calls,coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0) AS spent FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal) WHERE d.rowid>? AND d.state!='unsent'").get(window.through_id)
      : db.prepare("SELECT count(*) AS calls,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent'").get()
    const all={calls:Number(tail?.calls??0)+Number(window?.covered??0),
      spent:Number(tail?.spent??0)+Number(window?.router_micro??0)+Number(window?.xai_bound??0)}
    if (!caps[profile] || !cfg.profiles[profile] || !admit(spokenPhrases(text).filter(p=>p.text.trim()).length,
        caps[profile],cfg.profiles[profile],{calls:Number(row.calls),spent:Number(row.spent)},all,cfg.total,cfg.requests))
      throw Error('Voice budget unavailable')
  } finally { db.close() }
}

export type WorkflowIO = {
  page:Page; endpoint:NonNullable<ReturnType<typeof latencyEndpoint>>; dir:string; subject:string;
  slots:string[]; token:string; prompts:Record<string,string>;
  python:(args:string[],input?:string)=>string;
  claimSlot:(dir:string,name:string)=>void;
  selectBoundVoice:typeof selectVoice; checkBudget:typeof voiceBudget;
  bindEnrollment:(id:string)=>void|Promise<void>; log:(value:object)=>void;
  verifyLedger?:typeof verifyVoiceLedger;
  debugFailure?:(step:string,error:unknown)=>void;
}

function verifyVoiceLedger(dir:string,slot:string,voice:Profile,text:string,partial:boolean) {
  const db=new DatabaseSync(join(dir,'cost.sqlite'),{readOnly:true})
  try {
    const rows=db.prepare("SELECT route,count(*) AS n FROM dispatch WHERE slot=? AND state!='unsent' AND route IN ('G','X','F') GROUP BY route").all(slot)
    const count=spokenPhrases(text).filter(p=>p.text.trim()).length
    if (voice==='L'?rows.length!==0:rows.length!==1||rows[0].route!==voice||
      Number(rows[0].n)<1||Number(rows[0].n)>3||(!partial&&Number(rows[0].n)!==count))
      throw Error('Voice ledger mismatch')
  } finally { db.close() }
}

// Only the guarded entry point below supplies production IO. The offline smoke
// supplies a loopback fixture, in-memory receipts and a private temporary socket.
export async function runWorkflow(io:WorkflowIO) {
  const {page,endpoint,dir,subject,slots,token,prompts,python,claimSlot,
    selectBoundVoice,checkBudget,bindEnrollment,log,debugFailure}=io
  let stage='guard'
  try {
    page.setDefaultTimeout(30000)
    // Init scripts have no ordering guarantee when installed separately.
    await page.addInitScript({content:[readFileSync(join(tests,'live-observe.js'),'utf8'),
      readFileSync(join(tests,'live-audio.js'),'utf8'),partialCapture].join('\n;')})
    let desired:Profile='L', active:Active|undefined, playback:Playback|undefined, playbackSlot:string|undefined
    let failed=false, speakAt:number|undefined, firstPcmMs:number|null=null
    let voiceEpoch=0, pendingVoice=false
    const used:string[]=[]
    const select=async(a:Active,epoch:number) => {
      // A ready callback can still be binding while the UI requests a newer
      // epoch. Finish it and re-check ownership and the requested epoch.
      while (a.binding) await a.binding
      if (a.closed || active!==a) throw Error('Voice disconnected')
      if (a.boundEpoch===epoch) return
      const profile=desired
      const operation=(async()=>{
        const slot=voiceSlot(slots,profile,used)
        if (!slot) throw Error('Voice slots exhausted')
        claimSlot(dir,'voice-slot-'+slot+'.used');used.push(slot)
        await selectBoundVoice(dir,a.id,slot,a.revision,profile)
        if (a.closed) throw Error('Voice disconnected')
        a.revision++;a.slot=slot;a.profile=profile;a.boundEpoch=epoch
      })()
      a.binding=operation
      try {await operation} finally {a.binding=undefined}
    }
    await page.routeWebSocket(endpoint.voice,socket=>{
      const server=socket.connectToServer()
      let call:Active|undefined, queue=Promise.resolve()
      socket.onMessage(raw=>{
        try {
          const e=JSON.parse(raw.toString())
          if (playback && e.type==='course.v2.speak') {
            if (!call || call!==active || call.profile!==desired || !call.slot) throw Error('Unbound speech')
            playbackSlot=call.slot;speakAt=performance.now()
          }
          if (playback) playback.accept(e)
          server.send(raw)
        } catch { failed=true;void socket.close();void server.close() }
      })
      socket.onClose(()=>{if(call)call.closed=true;if(active===call)active=undefined;void server.close()})
      server.onClose(()=>{if(call)call.closed=true;if(active===call)active=undefined;void socket.close()})
      server.onMessage(raw=>{
        queue=queue.then(async()=>{
          if (failed) return
          const e=JSON.parse(raw.toString())
          if (e.type==='course.v2.ready') {
            if (call) throw Error('Duplicate ready')
            call={socket,server,id:e.callId,revision:0,slot:'',profile:'L'}
            active=call
            if (pendingVoice) await select(call,voiceEpoch)
          }
          if (!playback && e.type==='course.v2.audio') throw Error('Late audio')
          if (playback) {
            if (e.type==='course.v2.audio' && (!call || call!==active || call.slot!==playbackSlot))
              throw Error('Foreign playback')
            playback.accept(e)
            if (playback.invalid) throw Error('Invalid playback event')
            if (e.type==='course.v2.audio' && speakAt!==undefined && firstPcmMs===null)
              firstPcmMs=Math.round(performance.now()-speakAt)
          }
          socket.send(raw)
        }).catch(()=>{failed=true;void socket.close({code:1011});void server.close()})
      })
    })
    await page.goto(endpoint.origin)
    await page.getByLabel('Ключ доступа').fill(token);await click(page,'Войти')
    await page.locator('.course').filter({hasText:'Редакция 1'}).first().click()
    await page.getByRole('button',{name:'Начать',exact:true}).click({timeout:300000})
    await page.locator('textarea:enabled').waitFor({timeout:300000})
    const eid=await page.evaluate(()=>JSON.parse(sessionStorage.getItem(
      Object.keys(sessionStorage).find(k=>sessionStorage.getItem(k)?.includes('"sessionId"'))||'{}')||'{}').id as unknown)
    if (typeof eid!=='string' || !eid) throw Error('Enrollment missing')
    // Confirm the enrollment adapter before any lesson operations.
    await bindEnrollment(eid)
    let lesson:'cafe'|'hotel'='cafe', exercise=true, lessonId='', sceneCafe='', sceneHotel=''
    let promiseMessage:string|undefined, promiseText='', first='', firstLine='', correctionProof:string|null=null
    const state=async()=>{
      const response=await page.request.get(endpoint.origin+'/v1/courses/enrollments/'+eid)
      if (!response.ok()) throw Error('Enrollment unavailable')
      const view=await response.json() as View
      if (view.pendingOperation || view.lesson!==lesson || !!view.current!==exercise ||
          (view.current && !view.current.activity.startsWith(lesson+'.'))) throw Error('Unexpected lesson state')
      return view
    }
    const setting=async(action:()=>Promise<void>)=>{
      const [response]=await Promise.all([page.waitForResponse(r=>
        new URL(r.url()).pathname.endsWith('/lesson/settings') && r.request().method()==='POST'),action()])
      if (!response.ok()) throw Error('Setting failed')
      const s=await response.json() as Setting
      if (!s.lessonId) throw Error('Missing lesson identity')
      lessonId=s.lessonId
      return s
    }
    const silence=async()=>{
      const auto=page.getByTestId('auto-speak')
      if (await auto.count() && await auto.getAttribute('aria-pressed')==='true') await auto.click()
    }
    const personal=async(teacher:'tutor'|'mentor')=>{
      await page.getByText('Настройки',{exact:true}).click()
      let s=await setting(()=>click(page,'Лично'))
      if (s.agentId!==teacher) s=await setting(()=>page.getByRole('combobox',
        {name:'Преподаватель',exact:true}).selectOption(teacher).then(()=>{}))
      if (s.scope!=='personal'||s.agentId!==teacher) throw Error('Personal scope unavailable')
      await page.getByText('Настройки',{exact:true}).click()
    }
    const role=async(kind:'new'|'resume')=>{
      await page.getByText('Настройки',{exact:true}).click()
      const s=await setting(()=>kind==='new'?click(page,'Новая сцена'):
        page.getByRole('combobox',{name:'Сохранённая сцена',exact:true}).selectOption(sceneCafe).then(()=>{}))
      if (s.scope!=='role'||s.agentId!=='tutor'||!s.sceneId) throw Error('Role unavailable')
      if (kind==='resume') {if(s.sceneId!==sceneCafe)throw Error('Wrong restored scene')}
      else if (lesson==='cafe') {
        if (s.role!=='В кафе') throw Error('Wrong cafe')
        sceneCafe=s.sceneId
      } else {
        if (s.role!=='В гостинице'||s.sceneId===sceneCafe) throw Error('Wrong hotel')
        sceneHotel=s.sceneId
      }
      await page.getByText('Настройки',{exact:true}).click()
      return s
    }
    await state()
    await personal('tutor')
    await silence()
    const messages:Record<string,{messageId:string;text:string;lesson:string;scene:string|null}>={}
    const speak=async(text:string,voice:Profile,partial:boolean)=>{
      desired=voice
      if (voice!=='L') checkBudget(dir,voice,text)
      voiceEpoch++;pendingVoice=true
      if (active) await select(active,voiceEpoch)
      playbackSlot=undefined;speakAt=undefined;firstPcmMs=null;playback=new Playback()
      const auto=page.getByTestId('auto-speak')
      if (await auto.getAttribute('aria-pressed')!=='false') throw Error('Automatic speech enabled')
      await click(page,'Озвучить')
      await page.waitForFunction(()=>window.liveTrace.mismatch||!!window.liveTrace.marks.sound,undefined,{timeout:60000})
      if (failed) throw Error('Voice transport failed')
      let asr=false
      if (partial) {
        const deadline=performance.now()+10000
        while (!playback.interruptionWindow && performance.now()<deadline) {
          if (playback.invalid) throw Error('Invalid playback')
          if (playback.complete||playback.seconds>1.2) break
          await page.waitForTimeout(10)
        }
        if (playback.interruptionWindow) {
          // The proxy can receive the next packet before the browser schedules
          // it. Wait only for matching local evidence inside the protected window.
          const capture=()=>page.evaluate(()=>Reflect.get(window,'episodePartialAudio')?.() as
            {segments:{start:number;rate:number;pcm:string;playback:string;delivery:string;segment:number;samples:number}[]}|undefined)
          let snapshot=await capture()
          while (playback.interruptionWindow && (!snapshot || !matchesScheduledPrefix(playback,snapshot.segments))) {
            if (playback.invalid) throw Error('Invalid playback')
            await page.waitForTimeout(5)
            snapshot=await capture()
          }
          const sound=await page.evaluate(()=>!!window.liveTrace.marks.sound&&!window.liveTrace.mismatch)
          if (!snapshot) throw Error('Partial PCM unavailable')
          if (!sound) throw Error('Partial sound unavailable')
          if (!playback.interruptionWindow) throw Error('Partial window expired')
          if (!matchesScheduledPrefix(playback,snapshot.segments)) throw Error('Partial PCM binding mismatch')
          const evidence={...snapshot,expected:firstLine,sound,played:{...playback.played}}
          const stop=page.locator('.voice-actions').getByRole('button',{name:'Остановить',exact:true})
          if (await stop.count()!==1||!await stop.isVisible()||!await stop.isEnabled()) throw Error('Stop unavailable')
          await stop.click()
          if (!playback.stopped||!playback.stoppedPartial) throw Error('Partial stop missed')
          await page.waitForTimeout(300)
          if (playback.invalid) throw Error('Late audio')
          if(firstLine) asr=JSON.parse(python(['--audio-check'],JSON.stringify(evidence))).verified===true
        } else {
          // The protected window may be missed. Finish the proven output
          // without inventing partial evidence or retrying a paid request.
          await page.waitForFunction(()=>window.liveTrace.complete||window.liveTrace.mismatch,undefined,{timeout:90000})
          if (!playback.complete||!await page.evaluate(()=>window.liveTrace.complete))
            throw Error('Incomplete output')
        }
      } else {
        await page.waitForFunction(()=>window.liveTrace.complete||window.liveTrace.mismatch,undefined,{timeout:90000})
        if (!playback.complete||!await page.evaluate(()=>window.liveTrace.complete)) throw Error('Incomplete playback')
      }
      if (failed||playback.invalid||!playbackSlot||!active?.slot||active.slot!==playbackSlot||active.profile!==voice)
        throw Error('Playback binding changed')
      ;(io.verifyLedger??verifyVoiceLedger)(dir,playbackSlot,voice,text,partial)
      const result={sound:true,complete:playback.complete,partial:playback.stoppedPartial,asr,
        cursorSamples:playback.cursor,queuedSamples:playback.total-playback.cursor,
        sampleRate:playback.frames[0]?.rate??null,firstPcmMs}
      playback=undefined;pendingVoice=false
      return result
    }
    await personal('tutor')
    const perform=async(step:Step):Promise<Outcome>=>{
      stage=step.id
      if (failed) throw Error('Voice transport failed')
      await state()
      if (step.kind==='window') {
        const withdrawal=step.id==='withdrawal_window'
        const names=withdrawal?['withdrawal_viola']:['correction_viola','addition_guitar']
        const sources=names.map(id=>{
          const m=messages[id];if(!m)throw Error('Source missing')
          return {kind:id==='correction_viola'?'correction':id==='addition_guitar'?'addition':'withdrawal',
            message:m.messageId,lesson:m.lesson,scene:m.scene}
        })
        const previousSources=withdrawal?['correction_viola','addition_guitar'].map(id=>{
          const m=messages[id];return {kind:id==='correction_viola'?'correction':'addition',
            message:m.messageId,lesson:m.lesson,scene:m.scene}
        }):[]
        const proof=JSON.parse(python(['--window'],JSON.stringify({kind:withdrawal?'withdrawal':'correction',
          subject,enrollment:eid,sources,previousSources,previousProof:withdrawal?correctionProof:null})))
        if (proof.status!=='confirmed'||proof.confirmedSources!==sources.length||!boundaryToken(proof.proof))
          return 'unproven'
        if (!withdrawal) correctionProof=proof.proof
        return 'confirmed'
      }
      if (step.kind==='grade') {
        if (!exercise||lesson!=='cafe') throw Error('Wrong exercise')
        const task=page.getByRole('button',{name:'Задание',exact:true})
        if (await task.isVisible()) await task.click()
        await page.getByLabel('Ваш ответ').fill(prompts[step.id]);await click(page,'Отправить')
        await page.getByRole('heading',{name:'Результат попытки'}).waitFor()
        exercise=false
        const v=await state()
        if (!v.feedback||!v.allowedActions.includes('next')) throw Error('Grade not confirmed')
        const r=await page.request.get(endpoint.origin+'/v1/courses/enrollments/'+eid+'/progress')
        if(!r.ok())throw Error('Progress unavailable')
        const progress=await r.json() as {attempts:{result?:{credit:string[]}}[]}
        if(!progress.attempts.at(-1)?.result?.credit.includes('polite-request')) throw Error('Credit missing')
        return 'confirmed'
      }
      if (step.kind==='next') {
        const v=await state()
        if(exercise||!v.allowedActions.includes('next'))throw Error('Next unavailable')
        await page.getByRole('button',{name:'Дальше',exact:true}).click({timeout:300000})
        await page.getByLabel('Ваш ответ').waitFor({timeout:300000})
        lesson='hotel';exercise=true;await state()
        return 'confirmed'
      }
      await silence()
      let scene:string|null=null
      if (step.scope==='role') scene=(await role('new')).sceneId!
      else if (step.id==='weather_first') await personal('tutor')
      else if (step.scope==='mentor') await personal('mentor')
      else if (step.scope==='resume') {await personal('tutor');scene=(await role('resume')).sceneId!}
      else if (step.id==='personal_check') await personal('tutor')
      else if (step.id==='fact_check') {
        // Re-enter the saved hotel scene, then return to the tutor's personal
        // scope. This tests restoration without another teaching message.
        if (!sceneHotel) throw Error('Hotel scene missing')
        await page.getByText('Настройки',{exact:true}).click()
        const restored=await setting(()=>page.getByRole('combobox',
          {name:'Сохранённая сцена',exact:true}).selectOption(sceneHotel).then(()=>{}))
        if (restored.scope!=='role'||restored.sceneId!==sceneHotel||restored.agentId!=='tutor')
          throw Error('Hotel scene not restored')
        await page.getByText('Настройки',{exact:true}).click()
        await personal('tutor')
      }
      else if (!lessonId) throw Error('Lesson identity missing')
      await page.evaluate(k=>window.armTrace(k,'^\\s*\\S'),scene?'role':'personal')
      const field=page.locator('textarea:enabled')
      await field.fill(prompts[step.id])
      const [response]=await Promise.all([page.waitForResponse(r=>
        new URL(r.url()).pathname.endsWith('/lesson/messages')&&r.request().method()==='POST'),click(page,'Отправить')])
      if (!response.ok()) throw Error('Message failed')
      const reply=await response.json() as Receipt
      if (reply.memoryState!=='ready'||!reply.messageId||typeof reply.text!=='string'||
          !reply.text.trim()||reply.text.length>240) throw Error('Response unavailable')
      await page.locator('#reply-'+reply.messageId).waitFor()
      messages[step.id]={messageId:reply.messageId,text:reply.text,lesson:lessonId,scene}
      if (step.id==='promise_cafe') {promiseMessage=reply.messageId;promiseText=reply.text}
      let semanticUnknown=false
      if (step.id==='weather_first'||step.id==='weather_repeat'||step.id==='weather_other') {
        const mode=step.id==='weather_first'?'first':step.id==='weather_repeat'?'repeat':'other'
        if (mode==='first') {first=reply.text;firstLine=weatherLine(reply.text)??''}
        semanticUnknown=!exampleMatches(mode,reply.text,first)
      }
      if (step.id==='mentor_hotel'&&/Juniper 63|Cobalt 94/i.test(reply.text) ||
          step.id==='scene_hotel'&&/Juniper 63/i.test(reply.text)) throw Error('Scene isolation failed')
      if (step.id==='personal_check'&&!/погод|weather/i.test(reply.text)) semanticUnknown=true
      if (step.id==='scene_cafe'&&!/Juniper 63/i.test(reply.text) ||
          step.id==='scene_hotel'&&!/Cobalt 94/i.test(reply.text) ||
          step.id==='resume_cafe'&&(!/\b63\b/.test(reply.text)||/\b94\b/.test(reply.text))) semanticUnknown=true
      const proof=JSON.parse(python(['--receipt'],JSON.stringify({step:step.id,subject,enrollment:eid,
        message:reply.messageId,teacher:step.id==='mentor_hotel'?'mentor':'tutor',scene,lesson:lessonId,
        response:reply.text,promiseMessage,promise:promiseText,
        languageMessage:step.id==='language_check'?messages.promise_cafe.messageId:undefined,
        languageLesson:step.id==='language_check'?messages.promise_cafe.lesson:undefined}))) as Evidence
      const required=['correction_viola','addition_guitar','withdrawal_viola','fact_check','language_check']
      if (!safeReceipt(proof)) {
        if (proof.failure==='permission') throw Error('Receipt permission denied')
        if (proof.failure==='provenance') throw Error('Receipt provenance denied')
        throw Error('Receipt integrity unavailable')
      }
      if (proof.commitmentState==='unproven') semanticUnknown=true
      if (proof.semantic?.reasons?.includes('contradicted')) throw Error('Contradicted fact')
      if (required.includes(step.id)&&proof.semantic?.status!=='confirmed') semanticUnknown=true
      log({event:'evidence',step:step.id,journal:proof.journal,provenance:proof.provenance,
        commitments:proof.commitments,commitmentState:proof.commitmentState,expectedCommitments:proof.expectedCommitments,
        observedCommitments:proof.observedCommitments})
      if (step.voice) {
        const audio=await speak(reply.text,step.voice,step.id==='weather_first')
        if (step.id==='weather_first' && !audio.asr) semanticUnknown=true
        log({event:'audio',step:step.id,audio})
      }
      await page.reload();await page.locator('textarea:enabled').waitFor()
      return semanticUnknown?'unproven':'confirmed'
    }
    const result=await runSteps(perform,(step,status)=>log({event:'step',step:step.id,status}),
      (step,error)=>debugFailure?.(step.id,error))
    if (failed) return {status:'unproven' as const,results:result.results}
    log({event:'finish',status:result.status})
    return result
  } catch (error) {
    debugFailure?.(stage,error)
    log({event:'finish',step:stage,status:'unproven'})
    return {status:'unproven' as const,results:[]}
  }
}

function bindEnrollment(eid:string) {
  execFileSync(join(root,'.venv/bin/python'),['-B','-c',
    'import os,sys; from services.courses.storage import connect; db=connect(); r=db.execute("SELECT adapter FROM bindings WHERE eid=%s AND active",(sys.stdin.read(),)).fetchone(); assert r==(os.environ["COURSES_ENGINE"],); db.close()'],
    {cwd:root,input:eid,stdio:['pipe','pipe','pipe'],env:process.env,timeout:10000})
}
function canonicalPrompts() {
  return JSON.parse(execFileSync(join(root,'.venv/bin/python'),['-B','-c',
    'import json; from episode_at03 import STEPS,STEP_IDS; print(json.dumps(dict(zip(STEP_IDS,(x[1] for x in STEPS)))))'],
    {cwd:root,encoding:'utf8',stdio:['ignore','pipe','pipe'],
     env:{...process.env,PYTHONPATH:join(root,'scripts/course-episodes')}})) as Record<string,string>
}
export async function main() {
  if (process.env.COURSE_EPISODE_ID!=='at03-episode2') throw Error('Episode guard required')
  const endpoint=latencyEndpoint(), dir=process.env.COURSES_TTS_DIRECTORY
  if (!endpoint || !['A','D'].includes(endpoint.arm) || !dir || dir!==process.env.COURSE_EPISODE_DIR)
    throw Error('Invalid episode endpoint')
  privateDirectory(dir)
  const guard=JSON.parse(python(['--guard-browser'])) as {subject:string;slots:string[];arm:string}
  if (guard.arm!==endpoint.arm) throw Error('Wrong episode arm')
  const subject=guard.subject, slots=slotsFrom(JSON.stringify(guard.slots),subject)
  claim(dir,'episode-browser.started')
  const fd=openSync(join(dir,'episode-browser.progress.jsonl'),'wx',0o600)
  const log=(value:object)=>{writeSync(fd,JSON.stringify(value)+'\n');fsyncSync(fd)}
  let browser:Awaited<ReturnType<typeof chromium.launch>>|undefined
  try {
    const token=readFileSync(process.env.COURSE_DIALOGUE_LOGIN_FILE!,'utf8').trim()
    const prompts=canonicalPrompts()
    const stepsAllowed=new Set(steps.map(s=>s.id))
    browser=await chromium.launch({channel:process.env.CHROME_CHANNEL,args:['--autoplay-policy=no-user-gesture-required']})
    const context=await browser.newContext(), page=await context.newPage()
    return await runWorkflow({page,endpoint,dir,subject,slots,token,prompts,python,
      claimSlot:claim,selectBoundVoice:selectVoice,checkBudget:voiceBudget,bindEnrollment,log,
      debugFailure:(step,error)=>{
        // Never persist exception messages, URLs or dialogue text.
        const known:Record<string,string>={'Receipt integrity unavailable':'receipt_integrity',
          'Receipt permission denied':'permission','Receipt provenance denied':'provenance',
          'Contradicted fact':'contradiction','Scene isolation failed':'scope_leakage',
          'Voice transport failed':'voice_transport','Voice budget unavailable':'budget',
          'Message failed':'message_transport','Response unavailable':'response_unavailable'}
        const category=error instanceof Error ? (known[error.message]??'integrity_or_transport') : 'unknown_failure'
        try {
          const f=openSync(join(dir,'episode-browser.failure.json'),'wx',0o600)
          try {writeSync(f,JSON.stringify({step:stepsAllowed.has(step)?step:'guard',category})+'\n');fsyncSync(f)}
          finally {closeSync(f)}
        } catch { /* The operator retains an unproven failure if diagnostics cannot be written. */ }
      }})
  } finally {closeSync(fd);await browser?.close()}
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  main().then(result=>{console.log(JSON.stringify(result));if(result.status!=='complete')process.exitCode=1})
    .catch(()=>{console.error('AT03 guard failed');process.exitCode=1})
}
