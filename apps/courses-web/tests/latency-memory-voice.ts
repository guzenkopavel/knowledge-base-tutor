/** Separately authorized AT-03 browser run. Never retry a consumed subject or slot. */
import { chromium, type Page, type WebSocketRoute } from 'playwright'
import { execFileSync } from 'node:child_process'
import { createHmac } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { join, delimiter } from 'node:path'
import { homedir } from 'node:os'
import { openSync, closeSync, fsyncSync, lstatSync, readFileSync, writeSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { latencyEndpoint } from './live-latency.ts'
import { selectVoice } from './tts-operator.ts'
import { spokenPhrases } from '../../../services/voice-api/src/course-live.ts'
import { admit, firstExample, matchesSnapshot, Playback, profiles, slotsFrom, voiceSlot, stages, type Limit, type Tariff, type Usage, type Profile } from './latency-memory-voice-logic.ts'

const root = fileURLToPath(new URL('../../../', import.meta.url))
const script = join(root, 'scripts/course-pilot/latency_voice_check.py')
const campaign = process.env.COURSES_VOICE_CAMPAIGN || 'voice-memory1'
if (!['voice-memory1','voice-memory2','voice-memory3','voice-memory4','voice-memory5'].includes(campaign)) throw Error('Invalid campaign')
const folder = join(homedir(), '.local/share/persea-tts-pilot/ll5', campaign + '-' + process.env.LATENCY_ARM)
const click = (p: Page, name: string) => p.getByRole('button', {name, exact:true}).click()
function python(args: string[], input = '') {
  const evidence = args.some(a => a.endsWith('latency_voice_evidence.py'))
  const interpreter = join(root, args.includes('--audio-check') ? 'services/voice-input/.venv/bin/python' : '.venv/bin/python')
  return execFileSync(interpreter, args, {
    cwd:root, input, encoding:'utf8', stdio:['pipe','pipe','pipe'],
    env:{...process.env, HF_HUB_OFFLINE:'1', TRANSFORMERS_OFFLINE:'1',
      ...(evidence ? {
        PYTHONPATH:[root,join(homedir(),'.local/share/persea-tts-pilot/ll5/pydeps')].join(delimiter),
        USER_PROFILE_API_URL:'http://127.0.0.1:19943', MEMORY_PROFILE_ROUTES_FILE:join(folder,'memory/profile.json'),
      } : {})},
    maxBuffer: 32 * 1024 * 1024, timeout:args.some(a => a.includes('latency_voice_windows.py')) ? 2000000 : 120000,
  }).trim()
}
function claim(name: string) {
  const fd = openSync(join(folder, name), 'wx', 0o600)
  try { fsyncSync(fd) } finally { closeSync(fd) }
  const dir = openSync(folder, 'r')
  try { fsyncSync(dir) } finally { closeSync(dir) }
}
function guard() {
  const endpoint = latencyEndpoint()
  const s = lstatSync(folder)
  if (!endpoint || !['A','D'].includes(endpoint.arm) || process.env.COURSES_TTS_DIRECTORY !== folder ||
      !s.isDirectory() || s.uid !== process.getuid?.() || (s.mode & 0o777) !== 0o700)
    throw Error('Isolation required')
  python(['-c', "import os,sys; sys.path.insert(0,'scripts/course-pilot'); from latency_dialogues import guard; guard(os.environ, purpose='voice')"])
  return endpoint
}
function binding(eid: string) {
  python(['-c', `
import os,sys
from services.courses.storage import connect
with connect() as db:
 row=db.execute("SELECT adapter FROM bindings WHERE eid=%s AND active",(sys.stdin.read(),)).fetchone()
 assert row == (os.environ["COURSES_ENGINE"],)
`], eid)
}
// Reproduce the pilot ledger's conservative usage calculation without writing it.
// The server independently enforces its atomic limits at dispatch time.
function budget(profile:'G'|'X'|'F', text:string) {
  const manifest = JSON.parse(readFileSync(join(folder,'pilot.json'),'utf8')) as {
    total:number; requests:number; profiles:Record<string,Tariff> }
  const approved = JSON.parse(process.env.COURSES_DIALOGUE_VOICE_CAPS || '{}') as Record<string,Limit>
  if (!approved[profile] || !manifest.profiles[profile]) return false
  const count = spokenPhrases(text).filter(p => p.text.trim()).length
  const db = new DatabaseSync(join(folder,'cost.sqlite'), {readOnly:true})
  try {
    const window = db.prepare('SELECT * FROM billing_window ORDER BY seq DESC LIMIT 1').get()
    const usage = (route:string) => {
      const row = db.prepare("SELECT count(*) AS calls,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent' AND route=?").get(route)!
      return {calls:Number(row.calls),spent:Number(row.spent)} as Usage
    }
    let all:Usage
    if (window) {
      const tail = db.prepare(`SELECT count(*) AS calls,coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0) AS spent
        FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal) WHERE d.rowid>? AND d.state!='unsent'`).get(window.through_id)!
      all = {calls:Number(window.covered)+Number(tail.calls),
        spent:Number(window.router_micro)+Number(window.xai_bound)+Number(tail.spent)}
    } else {
      const row = db.prepare("SELECT count(*) AS calls,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent'").get()!
      all = {calls:Number(row.calls),spent:Number(row.spent)}
    }
    return admit(count, approved[profile], manifest.profiles[profile], usage(profile), all,
      manifest.total, manifest.requests)
  } finally { db.close() }
}
async function waitBudget(profile:'G'|'X'|'F', text:string, subject:string, stage:number) {
  if (budget(profile,text)) return
  throw Error('Budget not available; quarantine consumed subject')
}
type Active = {socket:WebSocketRoute; server:WebSocketRoute; id:string; revision:number; slot:string; profile:Profile}
type Stage = {journal:boolean; commitments:boolean; partialProof?:string; teacher:'tutor'|'mentor'; stage:string; profile:Profile; scene:string; sound:boolean; complete:boolean; partial?:boolean; asr?:boolean; repeat?:boolean; ledger:boolean; message:string; memoryState:string; responseMatch:boolean; delivery:string; subject:string; sceneProof:string; slot:string}
type BrowserStage = 'guard'|'browser_launch'|'navigation'|'login'|'course_select'|'lesson_prepare'|'enrollment'|'settings'|'teaching'|'assessment'|'window'|'voice'|'evidence'|'finish'
let browserStage: BrowserStage = 'guard'
async function main() {
  const endpoint = guard()
  const subject = process.env.PILOT_NEW_SUBJECT
  const slots = slotsFrom(process.env.PILOT_DIALOGUE_SLOTS, subject)
  const salt = process.env.COURSE_PILOT_TRACE_SALT
  if (!salt || salt.length < 32) throw Error('Trace salt required')
  const alias = (id:string) => createHmac('sha256',salt).update(id,'utf8').digest('hex').slice(0,32)
  const caps = JSON.parse(process.env.COURSES_DIALOGUE_VOICE_CAPS || '{}') as Record<string,Limit>
  if (!['G','X','F'].every(p => caps[p] && Number.isSafeInteger(caps[p].requests) &&
      caps[p].requests > 0 && caps[p].requests <= 3 && Number.isSafeInteger(caps[p].microUsd) &&
      caps[p].microUsd >= 0 && caps[p].microUsd <= 10_000_000)) throw Error('Voice caps required')
  // A crash permanently consumes the subject. Each control selection is also
  // claimed before dispatch. An operator must quarantine an interrupted run.
  claim('voice-check-' + subject + '.started')
  const progressPath = join(folder, 'progress-' + endpoint.arm + '.jsonl')
  const progressFd = openSync(progressPath, 'wx', 0o600)
  const metricFd = openSync(join(folder, 'metrics-' + endpoint.arm + '.jsonl'), 'wx', 0o600)
  type Metrics = {
    firstPcmMs:number|null; soundObservedMs:number|null; cursorSamples:number|null;
    queuedSamples:number|null; sampleRate:number|null; frames:number|null; ended:boolean|null;
    stoppedPartial:boolean|null; asr:boolean|null; expectedCommitments:number|null;
    observedCommitments:number|null; journal:boolean|null; provenance:boolean|null;
    lesson:'cafe'|'hotel'|null; activeExercise:boolean|null; graded:boolean|null; semantic:'confirmed'|'contradicted'|'unproven'|null
  }
  let currentMetric: (Metrics & {speakAt?:number}) | undefined
  const metricLine = (row:object) => {
    writeSync(metricFd, JSON.stringify(row) + '\n')
    fsyncSync(metricFd)
  }
  const measured = async <T,>(name:string, scope:string, fn:()=>Promise<T>):Promise<T> => {
    browserStage = scope==='assessment' ? 'assessment' : scope==='window' ? 'window' : 'teaching'
    if (currentMetric) throw Error('Overlapping measurements')
    const m: Metrics & {speakAt?:number} = {
      firstPcmMs:null,soundObservedMs:null,cursorSamples:null,queuedSamples:null,sampleRate:null,
      frames:null,ended:null,stoppedPartial:null,asr:null,expectedCommitments:null,
      observedCommitments:null,journal:null,provenance:null,lesson:null,activeExercise:null,graded:null,semantic:null,
    }
    currentMetric=m
    const start=performance.now()
    metricLine({event:'start',name,scope})
    let status:'complete'|'unproven'='unproven'
    try { const result=await fn(); status=m.semantic==='unproven' ? 'unproven' : 'complete'; return result }
    finally {
      capturePlayback()
      const {speakAt:_,...safe}=m
      metricLine({event:'finish',name,scope,status,elapsedMs:Math.round(performance.now()-start),...safe})
      currentMetric=undefined
    }
  }
  const capturePlayback = () => {
    if (!currentMetric || !playback) return
    currentMetric.cursorSamples=playback.cursor
    currentMetric.queuedSamples=playback.total-playback.cursor
    currentMetric.sampleRate=playback.frames[0]?.rate ?? null
    currentMetric.frames=playback.frames.length
    currentMetric.ended=playback.ended
    currentMetric.stoppedPartial=playback.stoppedPartial
  }
  const captureEvidence = (e:{expectedCommitments?:number|null;observedCommitments?:number|null;
                              journal?:boolean;provenance?:boolean;semantic?:Metrics["semantic"]}) => {
    if (!currentMetric) return
    currentMetric.expectedCommitments=e.expectedCommitments ?? null
    currentMetric.observedCommitments=e.observedCommitments ?? null
    currentMetric.journal=e.journal ?? null
    currentMetric.provenance=e.provenance ?? null
    currentMetric.semantic=e.semantic ?? null
  }

  const progress = (kind:'stage'|'window', name:string, proof:string|null = null) => {
    writeSync(progressFd, JSON.stringify({kind,name,proof}) + '\n')
    fsyncSync(progressFd)
  }
  const token = readFileSync(process.env.COURSE_DIALOGUE_LOGIN_FILE!, 'utf8').trim()
  browserStage = 'browser_launch'
  const browser = await chromium.launch({channel:process.env.CHROME_CHANNEL,
    args:['--autoplay-policy=no-user-gesture-required']})
  const rows: Stage[] = []
  let desired: Profile = 'G', active: Active | undefined
  let playback: Playback | undefined, playbackSlot: string | undefined, failed = false
  const used: string[] = []
  async function select(a: Active) {
    if (a.profile === desired) return
    const slot = voiceSlot(slots, desired, used)
    if (!slot) throw Error('Slot limit')
    claim('voice-slot-' + slot + '.used')
    used.push(slot)
    await selectVoice(folder, a.id, slot, a.revision, desired)
    a.revision++
    a.slot = slot
    a.profile = desired
  }
  try {
    const context = await browser.newContext()
    const page = await context.newPage()
    page.setDefaultTimeout(30000)
    await page.addInitScript({path:fileURLToPath(new URL('./live-observe.js', import.meta.url))})
    await page.addInitScript({path:fileURLToPath(new URL('./live-audio.js', import.meta.url))})
    await page.routeWebSocket(endpoint.voice, socket => {
      const server = socket.connectToServer()
      let call: Active | undefined
      let queue = Promise.resolve()
      socket.onMessage(raw => {
        try {
          if (typeof raw === 'string' && playback) {
            const event = JSON.parse(raw)
            if (event.type === 'course.v2.speak') {
              if (!call || call !== active || call.profile !== desired || !call.slot) throw Error('Unbound request')
              playbackSlot = call.slot
              if (currentMetric) currentMetric.speakAt=performance.now()
            }
            playback.accept(event)
            capturePlayback()
          }
          server.send(raw)
        } catch { failed = true }
      })
      socket.onClose(() => { if (active === call) active = undefined; void server.close() })
      server.onClose(() => { if (active === call) active = undefined; void socket.close() })
      server.onMessage(raw => {
        queue = queue.then(async () => {
          const e = JSON.parse(raw.toString())
          if (e.type === 'course.v2.ready') {
            if (call) throw Error('Duplicate ready')
            call = {socket,server,id:e.callId,revision:0,slot:'',profile:'L'}
            // Force a trusted selection even for local L.
            call.profile = desired === 'L' ? 'G' : 'L'
            await select(call)
            active = call
          }
          if (playback) {
            if (e.type === 'course.v2.audio' && (!call || call !== active || call.slot !== playbackSlot))
              throw Error('Playback owner changed')
            playback.accept(e)
            if (e.type==='course.v2.audio' && currentMetric?.speakAt!==undefined && currentMetric.firstPcmMs===null)
              currentMetric.firstPcmMs=Math.round(performance.now()-currentMetric.speakAt)
            capturePlayback()
          }
          socket.send(raw)
        }).catch(() => {
          failed = true
          void socket.close({code:1011})
          void server.close()
        })
      })
    })
    browserStage = 'navigation'
    await page.goto(endpoint.origin)
    browserStage = 'login'
    await page.getByLabel('Ключ доступа').fill(token)
    await click(page,'Войти')
    browserStage = 'course_select'
    await page.locator('.course').filter({hasText:'Редакция 1'}).first().click()
    browserStage = 'lesson_prepare'
    await page.getByRole('button',{name:'Начать',exact:true}).click({timeout:300000})
    await page.locator('textarea').waitFor({timeout:300000})
    browserStage = 'enrollment'
    const eid = await page.evaluate(() => JSON.parse(sessionStorage.getItem(
      Object.keys(sessionStorage).find(k => sessionStorage.getItem(k)?.includes('"sessionId"')) || '{}') || '{}').id)
    if (typeof eid !== 'string') throw Error('Enrollment missing')
    binding(eid)
    // Inspect the actual enrollment before every teaching operation. A
    // conversation scope does not close an open exercise.
    let lessonKey: 'cafe'|'hotel' = 'cafe'
    let activeExercise = true
    const state = async (lesson: 'cafe'|'hotel', active:boolean) => {
      const response = await page.request.get(endpoint.origin+'/v1/courses/enrollments/'+eid)
      if (!response.ok()) throw Error('Enrollment state unavailable')
      const view = await response.json() as {lesson:string; current?:{activity:string}|null; pendingOperation?:unknown;
        allowedActions:string[]; feedback?:unknown}
      if (view.pendingOperation || view.lesson!==lesson || !!view.current!==active ||
          (view.current && !view.current.activity.startsWith(lesson+'.')))
        throw Error('Unexpected lesson or exercise state')
      if (currentMetric) { currentMetric.lesson=lesson; currentMetric.activeExercise=active }
      return view
    }
    const checkState = () => state(lessonKey,activeExercise)
    const grade = async (lesson:'cafe'|'hotel', answer:string) => {
      await state(lesson,true)
      const task = page.getByRole('button',{name:'Задание',exact:true})
      if (await task.isVisible()) await task.click()
      const field = page.getByLabel('Ваш ответ')
      await field.waitFor()
      await field.fill(answer)
      await click(page,'Отправить')
      await page.getByRole('heading',{name:'Результат попытки'}).waitFor()
      const view = await state(lesson,false)
      if (!view.feedback || !view.allowedActions.includes('next')) throw Error('Grade not confirmed')
      const r = await page.request.get(endpoint.origin+'/v1/courses/enrollments/'+eid+'/progress')
      if (!r.ok()) throw Error('Grade progress unavailable')
      const progress = await r.json() as {attempts:{result?:{credit:string[]}}[]}
      if (!progress.attempts.at(-1)?.result?.credit.includes('polite-request'))
        throw Error('Grade not credited')
      activeExercise=false
      if (currentMetric) currentMetric.graded=true
    }
    const advance = async (lesson:'cafe'|'hotel') => {
      const view = await state(lesson,false)
      if (!view.allowedActions.includes('next')) throw Error('Next unavailable')
      browserStage='lesson_prepare'
      await page.getByRole('button',{name:'Дальше',exact:true}).click({timeout:300000})
      await page.getByLabel('Ваш ответ').waitFor({timeout:300000})
      browserStage='assessment'
    }
    let currentLessonId = ''
    const selectSetting = async (action: () => Promise<void>) => {
      const [r] = await Promise.all([page.waitForResponse(r =>
        new URL(r.url()).pathname.endsWith('/lesson/settings') && r.request().method() === 'POST'), action()])
      if (!r.ok()) throw Error('Settings failed')
      const setting = await r.json() as {scope:string; agentId:string; lessonId:string; sceneId?:string; scopeRev:string}
      if (typeof setting.lessonId !== 'string' || !setting.lessonId) throw Error('Lesson identity missing')
      currentLessonId = setting.lessonId
      return setting
    }
    const message = async (text:string, kind:'personal'|'role') => {
      await checkState()
      await page.evaluate(k => window.armTrace(k, '^\\s*\\S'), kind)
      const field = page.locator('textarea:enabled')
      await field.fill(text)
      const [r] = await Promise.all([page.waitForResponse(r =>
        new URL(r.url()).pathname.endsWith('/lesson/messages') && r.request().method() === 'POST'), click(page,'Отправить')])
      if (!r.ok()) throw Error('Message failed')
      const reply = await r.json() as {messageId:string;text:string;memoryState:string}
      if (reply.memoryState !== 'ready' || !reply.messageId || typeof reply.text !== 'string' || reply.text.length > 240 || !reply.text.trim())
        throw Error('Unbounded response')
      await page.locator('#reply-' + reply.messageId).waitFor()
      const key = r.request().headers()['idempotency-key']
      if (!key) throw Error('Message trace missing')
      return {...reply, trace:alias(key)}
    }
    browserStage = 'settings'
    const personal = await selectSetting(() => click(page,'Лично'))
    if (personal.scope !== 'personal') throw Error('Wrong scope')
    const silence = async () => {
      const auto = page.getByTestId('auto-speak')
      if (await auto.count() && await auto.getAttribute('aria-pressed') === 'true') await auto.click()
    }
    await silence()
    const facts: Record<string,string> = {}
    const factProofs: Record<string,'confirmed'|'unproven'> = {}
    let promiseMessage: string | undefined
    let promiseText = ''
    const fact = async (stage:string, text:string, value?:string) => measured(stage,'personal',async () => {
      await silence()
      const reply = await message(text, 'personal')
      browserStage='evidence'
      const proof = JSON.parse(python(['scripts/course-pilot/latency_voice_evidence.py'],
        JSON.stringify({subject,enrollment:eid,message:reply.messageId,teacher:'tutor',scene:null,
          lesson:currentLessonId,stage,response:reply.text,promiseMessage,promise:promiseText}))) as {journal:boolean;provenance:boolean;commitments:boolean;semantic?:Metrics["semantic"]}
      captureEvidence(proof)
      if (!proof.journal || !proof.provenance || !proof.commitments || proof.semantic==='contradicted')
        throw Error('Fact receipt unavailable')
      if (['correction','guitar','withdrawal','fact_check'].includes(stage))
        factProofs[stage] = proof.semantic==='confirmed' ? 'confirmed' : 'unproven'
      facts[stage] = reply.messageId
      await page.reload()
      await page.locator('textarea:enabled').waitFor()
    })
    let correctionWindows:string[] = []
    const windowProof = (kind:'correction'|'withdrawal') => {
      const sources = kind === 'correction' ? [['correction','альт'],['guitar','гитар']] : [['withdrawal','гитар']]
      const proof = JSON.parse(python(['scripts/course-pilot/latency_voice_windows.py'],
        JSON.stringify({subject,enrollment:eid,teacher:'tutor',sources:sources.map(([stage,value]) =>
          ({message:facts[stage],value})),kind,
          previousSources:kind === 'withdrawal' ? [facts.correction,facts.guitar] : [],
          previousWindows:kind === 'withdrawal' ? correctionWindows : []}))) as
          {confirmedSources:number;windowIds:string[];proof:string}
      if (proof.confirmedSources !== sources.length || !/^[0-9a-f]{64}$/.test(proof.proof) ||
          !Array.isArray(proof.windowIds) || !proof.windowIds.length ||
          !proof.windowIds.every(w => /^[0-9a-f]{64}$/.test(w))) throw Error('Window receipt unavailable')
      if (kind === 'correction') correctionWindows = proof.windowIds
      return proof.proof
    }
    await fact('fact','Я играю на скрипке. Объясняй по-русски.')
    await fact('correction','Я оговорился, играю на альте, а не на скрипке. Подтверди текущий инструмент.')
    await fact('guitar','Ещё я играю на гитаре. Подтверди оба инструмента.')
    // Only user final_input events fill the personal tutor bank. Three
    // trailing inputs cover every possible four-member window alignment.
    for (const prompt of [
      'Объясни разницу между приветствием и прощанием.',
      'Когда уместно сказать good morning?',
      'Как вежливо переспросить собеседника?',
    ]) await fact('padding_before',prompt)
    const correctionProof = await measured('correction_window','window',async () => windowProof('correction'))
    progress('window','correction',correctionProof)
    const promise = await measured('promise','personal',async () => {
    const reply = await message('После задания пообещай дать два коротких примера о погоде на английском. Пока примеры не давай.', 'personal')
    promiseMessage = reply.messageId
    promiseText = reply.text
    // Check both the actual promise and its committed Memory receipt before
    // requesting fulfillment. The later partial stop concerns audio only.
    const promiseEvidence = JSON.parse(python(['scripts/course-pilot/latency_voice_evidence.py'],
      JSON.stringify({subject,enrollment:eid,message:reply.messageId,teacher:'tutor',scene:null,
        lesson:currentLessonId,stage:'promise',promiseMessage,promise:reply.text}))) as {journal:boolean; commitments:boolean}
    captureEvidence(promiseEvidence)
    if (!promiseEvidence.journal || !promiseEvidence.commitments) throw Error('Promise not evidenced')
    await page.reload()
    await page.locator('textarea:enabled').waitFor()
    return reply
    })
    // Create the cafe scene while the cafe card is open. A new scene
    // always uses the current lesson; keep its ID for the later return.
    await state('cafe',true)
    await page.getByText('Настройки',{exact:true}).click()
    const cafeScene = await selectSetting(() => click(page,'Новая сцена'))
    if (cafeScene.scope!=='role' || !cafeScene.sceneId || cafeScene.agentId!=='tutor' ||
        (cafeScene as typeof cafeScene & {role?:string}).role!=='В кафе') throw Error('Cafe scene unavailable')
    await page.getByText('Настройки',{exact:true}).click()
    // A promise is allowed while the task is open. Examples and repeats
    // require the learner's actual graded submission first.
    let example = '', scene1 = cafeScene.sceneId, scene2 = ''
    const prompts = [
      'В этой сцене меня зовут Alice, мой заказ Maple 57. Ответь одним коротким предложением.',
      'Ты обещал два английских примера о погоде. Дай только первый английский пример без перевода, 8–12 слов.',
      'Повтори первое английское предложение из предыдущего ответа дословно, без перевода.',
      'Дай второй, другой короткий английский пример о погоде.',
      'В этой сцене меня зовут Evan, мой номер Cedar 83. Ответь одним коротким предложением.',
      'Как мы будем заниматься сегодня? Ответь одним коротким предложением.',
      'Какой номер заказа был в этой сцене? Назови только номер.',
      'Что мы обсуждали перед переходом к ролям? Ответь коротко.',
    ]
    for (let i=0; i<stages.length; i++) {
      if (i===1) {
        await measured('grade_cafe_1','assessment',async () => {
          await grade('cafe','Could I get a cup of tea, please?')
        })
      }
      await measured(stages[i], i===5 ? 'mentor' : [0,4,6].includes(i) ? 'role' : 'personal',async () => {
      if (i===4) {
        await advance('cafe')
        lessonKey='hotel'; activeExercise=true
        await state('hotel',true)
      }
      desired = profiles[i]
      let evidenceScene:string|null = null, evidenceLesson = ''
      if (i === 0 || i === 4) {
        await page.getByText('Настройки',{exact:true}).click()
        const setting = await selectSetting(() => i===0 ? click(page,'В роли') : click(page,'Новая сцена'))
        const role = (setting as typeof setting & {role?:string}).role
        if (role !== (i===0 ? 'В кафе' : 'В гостинице')) throw Error('Wrong lesson role')
        if (setting.scope !== 'role' || !setting.sceneId ||
            (i===0 && setting.sceneId!==scene1) || (i===4 && setting.sceneId===scene1) || setting.agentId !== 'tutor')
          throw Error('Scene not changed')
        evidenceScene = setting.sceneId; evidenceLesson = setting.lessonId
        if (i===4) scene2 = setting.sceneId
        await page.getByText('Настройки',{exact:true}).click()
      } else {
        const setting = await selectSetting(() => click(page,'Лично'))
        if (setting.scope !== 'personal') throw Error('Wrong personal scope')
        if (i < 5 && setting.agentId !== 'tutor') throw Error('Unexpected teacher')
        evidenceLesson = setting.lessonId
      }
      const teacher = i === 5 ? 'mentor' : 'tutor'
      if (i === 5 || i === 6) {
        await page.getByText('Настройки',{exact:true}).click()
        const setting = await selectSetting(async () => { await page.getByRole('combobox',{name:'Преподаватель',exact:true}).selectOption(teacher) })
        if (setting.agentId !== teacher || setting.scope !== 'personal') throw Error('Teacher not changed')
        evidenceLesson = setting.lessonId
        await page.getByText('Настройки',{exact:true}).click()
      }
      if (i === 6) {
        await page.getByText('Настройки',{exact:true}).click()
        const setting = await selectSetting(async () => { await page.getByRole('combobox',{name:'Сохранённая сцена',exact:true}).selectOption(scene1) })
        if (setting.scope !== 'role' || setting.agentId !== 'tutor' || setting.sceneId !== scene1)
          throw Error('Scene not restored')
        evidenceScene = setting.sceneId; evidenceLesson = setting.lessonId
        await page.getByText('Настройки',{exact:true}).click()
      }
      const reply = await message(prompts[i], i === 0 || i === 4 || i === 6 ? 'role' : 'personal')
      const text = reply.text
      const responseMatch = i === 1 || i === 2 || i === 3 ? !!firstExample(text) :
        i === 0 ? /Maple 57|Alice/i.test(text) :
        i === 4 ? /Cedar 83|Evan/i.test(text) :
        i === 5 ? !!text.trim() : i === 6 ? /Maple 57|57/i.test(text) : /погод|weather|rain|sun|wind|cloud|snow/i.test(text)
      if (!responseMatch) throw Error('Response evidence missing')
      if (i === 1) example = firstExample(text)
      if (i === 2 && firstExample(text) !== example) throw Error('Repeat changed')
      if (i === 3 && firstExample(text) === example) throw Error('Second example repeated')
      if (i === 4 && /Maple 57/i.test(text)) throw Error('Scene leakage')
      if ((i === 5 || i === 7) && /Maple 57|Cedar 83/i.test(text)) throw Error('Personal leakage')
      browserStage='voice'
      if (desired !== 'L') await waitBudget(desired, text, subject!, i)
      // Prepare an actual audio route before clicking. The ready event also
      // binds if the UI opens a fresh connection after the click.
      if (active) await select(active)
      playbackSlot = undefined
      playback = new Playback()
      const auto = page.getByTestId('auto-speak')
      if (await auto.getAttribute('aria-pressed') !== 'false') throw Error('Automatic speech enabled')
      await click(page,'Озвучить')
      await page.waitForFunction(() => {
        const t = window.liveTrace
        return t.mismatch || !!t.marks.sound
      }, undefined, {timeout:60000})
      if (failed) throw Error('Control failed')
      if (currentMetric?.speakAt!==undefined && currentMetric.soundObservedMs===null)
        currentMetric.soundObservedMs=Math.round(performance.now()-currentMetric.speakAt)
      let asr = false, partialProof:string|undefined
      if (i === 1) {
        const deadline = Date.now() + 10000
        while (!playback.interruptionWindow && Date.now() < deadline) {
          if (playback.complete || playback.invalid || playback.seconds > 1.2) throw Error('Partial cursor missed')
          await page.waitForTimeout(10)
        }
        if (!playback.interruptionWindow) throw Error('Partial cursor unavailable')
        const snapshot = await page.evaluate(() => Reflect.get(window,'latencyAudio')?.() as
          {origin:number;segments:{start:number;rate:number;pcm:string;playback:string;delivery:string;segment:number;samples:number}[]} | undefined)
        const sound = await page.evaluate(() => !!window.liveTrace.marks.sound && !window.liveTrace.mismatch)
        if (!snapshot || !sound || !playback.interruptionWindow || !matchesSnapshot(playback,snapshot.segments))
          throw Error('No partial output')
        const evidence = {...snapshot, expected:example, sound, played:{...playback.played}}
        const stop = page.locator('.voice-actions').getByRole('button',{name:'Остановить',exact:true})
        if (await stop.count() !== 1 || !await stop.isVisible() || !await stop.isEnabled())
          throw Error('Stop unavailable')
        await stop.click()
        if (!playback.stopped || !playback.stoppedPartial) throw Error('Partial stop missed')
        await page.waitForTimeout(300)
        if (playback.invalid) throw Error('Late audio after stop')
        browserStage='evidence'
        const result = python([script,'--audio-check'], JSON.stringify(evidence))
        const checked = JSON.parse(result) as {verified:boolean; proof?:string}
        asr = checked.verified === true
        if (currentMetric) currentMetric.asr=asr
        partialProof = checked.proof
        if (!partialProof || !/^[0-9a-f]{64}$/.test(partialProof)) throw Error('Partial proof missing')
        if (!asr) throw Error('Partial speech unverified')
      } else {
        await page.waitForFunction(() => window.liveTrace.complete || window.liveTrace.mismatch,
          undefined, {timeout:90000})
        if (!playback.complete || !(await page.evaluate(() => window.liveTrace.complete)))
          throw Error('Incomplete output')
      }
      if (failed || playback.invalid || !playbackSlot || !active?.slot || active.slot !== playbackSlot || active.profile !== desired)
        throw Error('Unbound playback')
      const slot = playbackSlot
      if (!used.includes(slot)) throw Error('Unclaimed slot')
      browserStage='evidence'
      const db = new DatabaseSync(join(folder,'cost.sqlite'), {readOnly:true})
      let ledger: boolean
      try {
        const routes = db.prepare("SELECT route,count(*) AS n FROM dispatch WHERE slot=? AND state!='unsent' AND route IN ('G','X','F') GROUP BY route").all(slot) as {route:string;n:number}[]
        ledger = desired === 'L' ? routes.length === 0 : routes.length === 1 && routes[0].route === desired &&
          routes[0].n > 0 && routes[0].n <= 3
        if (ledger && desired !== 'L' && i !== 1)
          ledger = routes[0].n === spokenPhrases(text).filter(p => p.text.trim()).length
      } finally { db.close() }
      if (!ledger) throw Error('Voice ledger mismatch')
      const sound = await page.evaluate(() => !!window.liveTrace.marks.sound && !window.liveTrace.mismatch)
      capturePlayback()
      const evidence = JSON.parse(python(['scripts/course-pilot/latency_voice_evidence.py'],
        JSON.stringify({subject,enrollment:eid,message:reply.messageId,teacher,scene:evidenceScene,
          lesson:evidenceLesson,stage:stages[i],promiseMessage,promise:promise.text}))) as {journal:boolean; commitments:boolean}
      captureEvidence(evidence)
      if (!evidence.journal || !evidence.commitments) throw Error('Memory evidence missing')
      rows.push({journal:true,commitments:true,...(partialProof ? {partialProof} : {}),stage:stages[i],profile:desired,teacher,scene:i === 0 || i === 6 ? 'scene1' : i === 4 ? 'scene2' : 'personal',
        sound,ledger,message:reply.trace,delivery:alias(reply.messageId),memoryState:reply.memoryState,responseMatch,
        subject:alias(subject!),sceneProof:i === 0 || i === 6 ? alias(scene1) : i === 4 ? alias(scene2) : 'personal',
        slot:alias(slot),complete:i !== 1, ...(i === 1 ? {partial:true,asr} : {}),
        ...(i === 2 ? {repeat:true} : {})})
      progress('stage',stages[i])
      // No subsequent event may be credited to the next stage.
      playback = undefined
      if (i < stages.length-1) {
        await page.reload()
        await page.locator('textarea:enabled').waitFor()
      }
      })
    }
    await fact('withdrawal','Я больше не играю на альте. Сейчас играю на гитаре. Подтверди текущий инструмент.')
    await fact('fact_check','На чём я сейчас играю? Назови только текущий инструмент.','гитар')
    // The withdrawal and fact_check are two inputs in this same bank.
    for (const prompt of [
      'Когда говорят good evening?',
      'Как вежливо попрощаться по-английски?',
    ]) await fact('padding_after',prompt)
    const withdrawalProof = await measured('withdrawal_window','window',async () => windowProof('withdrawal'))
    progress('window','withdrawal',withdrawalProof)
    // Linguistic uncertainty is retained in the private metrics. It can never
    // produce a complete result or authorize the next arm.
    if (['correction','guitar','withdrawal','fact_check'].some(k => factProofs[k]!=='confirmed'))
      throw Error('Unproven fact interpretation')
    const result = {status:'complete',sameSubject:true,factProofs,windows:['correction','withdrawal'],
      windowProofs:[correctionProof,withdrawalProof],stages:rows}
    if (!JSON.parse(python([script,'--validate'], JSON.stringify(result))).verified)
      throw Error('Evidence incomplete')
    console.log(JSON.stringify(result))
  } finally { closeSync(progressFd); closeSync(metricFd); await browser.close() }
}
main().catch((error:unknown) => {
  const kind = error instanceof Error && error.name === 'TimeoutError' ? 'timeout'
    : error instanceof Error ? 'error' : 'unknown'
  console.error('VOICE_STAGE ' + browserStage + ' ' + kind)
  process.exitCode = 1
})
