import { loginRegistered, selectRegisteredCourse, checkEnrollment, waitGradeResult } from './course-fixture-proof.ts'
/** Isolated AT-04 browser probes. Never logs transcripts, tokens or audio. */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { openSync, closeSync, fsyncSync, realpathSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { spokenPhrases } from '../../../services/voice-api/src/course-live.ts'
import { readFileSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { latencyEndpoint } from './live-latency.ts'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { chromium } from 'playwright'
import { learner, qualityCampaign, verifyBinding, verifyLatencyFixture } from './live-fixtures.ts'
import { bindTts } from './tts-operator.ts'
import type { DTO } from '@persea/courses-contracts'

export function qualityCorpus() {
  const path = new URL('../../../KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md', import.meta.url)
  const source = readFileSync(path, 'utf8')
  assert.equal(createHash('sha256').update(source).digest('hex'),
    '51a88681250c1decbd6f93bc17bc733744275b6a8bcfab004247ae9e58e6e44a')
  const rows = new Map([...source.matchAll(/^\| (\d\d) \| ([^|]+?) \|/gm)].map(m => [m[1], m[2]]))
  assert.equal(rows.size, 12)
  return [1,2].flatMap(pass => ['02','03','04','05','06','11','12'].map(row =>
    ({ id:row+'-'+pass, text:rows.get(row)! })))
}
export const normalized = (text: string) => text.trim().replace(/\s+/gu, ' ')

declare global {
  interface Window { qualityCursor: { completed: number; invalid: boolean } }
}

// Observe the actual socket cursor separately for each explicit replay.
// Do not retain audio or protocol identifiers outside the page.
export function installQualityCursor() {
  const state: Window['qualityCursor'] = { completed:0, invalid:false }
  window.qualityCursor = state
  let request: string | undefined, playback: string | undefined, ended = false, counted = false
  let lengths: number[] = [], played: number[] = []
  const check = () => {
    if (ended && !counted && lengths.length && lengths.every((n,i) => played[i] === n)) {
      counted = true
      state.completed++
    }
  }
  const Native = window.WebSocket
  window.WebSocket = class extends Native {
    constructor(...args: ConstructorParameters<typeof WebSocket>) {
      super(...args)
      this.addEventListener('message', ({data}) => {
        if (typeof data !== 'string') return
        let e
        try { e = JSON.parse(data) } catch { state.invalid=true; return }
        if (e.requestId !== request || !request) return
        if (e.type === 'course.v2.audio') {
          playback ??= e.playbackId
          if (ended || playback !== e.playbackId || e.segment !== lengths.length) {
            state.invalid=true
            return
          }
          lengths.push(atob(e.pcm).length / 2)
        }
        if (e.type === 'course.v2.audioEnd' && playback === e.playbackId) { ended=true; check() }
      })
    }
  }
  const send = Native.prototype.send
  Native.prototype.send = function(raw) {
    if (typeof raw === 'string') {
      let e
      try { e=JSON.parse(raw) } catch { state.invalid=true; return }
      if (e.type === 'course.v2.speak') {
        request=e.requestId; playback=undefined; ended=counted=false; lengths=[]; played=[]
      }
      if (e.type === 'course.v2.played' && e.requestId === request && e.playbackId === playback) {
        const n=lengths[e.segment]
        if (!n || e.playedSamples > n || e.playedSamples < (played[e.segment] ?? 0)) state.invalid=true
        else played[e.segment]=e.playedSamples
        check()
      }
    }
    return send.call(this,raw)
  }
}

// Capture only PCM associated with the current authorized playback. The output
// clock and the client's played cursor must both reach the end.
export const qualityCaptureScript = String.raw`
;(() => {
  const state = window.qualityCapture = { completed:0, invalid:false }
  let request, delivery, playback, owner, stopped, ended, counted, frames, played, scheduled, context
  const reset = () => {
    playback = context = undefined
    ended = counted = stopped = false
    frames = []; played = []; scheduled = []
  }
  reset()
  const check = () => {
    const stamp = context?.getOutputTimestamp()
    if (ended && !counted && frames.length && scheduled.length === frames.length &&
        frames.every((f,i) => played[i] === f.samples) && stamp?.performanceTime > 0 &&
        stamp.contextTime >= scheduled.at(-1).start + scheduled.at(-1).samples / scheduled.at(-1).rate) {
      counted = true; state.completed++
    }
  }
  const Native = window.WebSocket
  window.WebSocket = class extends Native {
    constructor(...args) {
      super(...args)
      this.addEventListener('message', ({data}) => {
        if (typeof data !== 'string' || !request || this !== owner) return
        let e
        try { e = JSON.parse(data) } catch { state.invalid = true; return }
        if (e.requestId !== request) return
        if (e.type === 'course.v2.audio') {
          playback ??= e.playbackId
          const bytes = Uint8Array.from(atob(e.pcm), c => c.charCodeAt(0))
          if (stopped || ended || playback !== e.playbackId || delivery !== e.deliveryId ||
              e.segment !== frames.length || bytes.length % 2 || frames.length >= 1000) {
            state.invalid = true; return
          }
          frames.push({playback, delivery, segment:e.segment, samples:bytes.length/2,
            rate:e.sampleRate, pcm:e.pcm, bytes})
        }
        if (e.type === 'course.v2.audioEnd') {
          if (!playback || playback !== e.playbackId) state.invalid = true
          else ended = true
          check()
        }
      })
    }
  }
  const send = Native.prototype.send
  Native.prototype.send = function(raw) {
    if (typeof raw === 'string') {
      let e
      try { e = JSON.parse(raw) } catch { return send.call(this,raw) }
      if (e.type === 'course.v2.speak') { request=e.requestId; delivery=e.deliveryId; owner=this; reset() }
      if (e.type === 'course.v2.stop' && e.requestId === request && this === owner) stopped=true
      if (e.type === 'course.v2.played' && this === owner && e.requestId === request && e.playbackId === playback) {
        const f = frames[e.segment], n = e.playedSamples
        if (!f || !Number.isSafeInteger(n) || n < (played[e.segment] ?? 0) || n > f.samples ||
            frames.slice(0,e.segment).some((p,i) => played[i] !== p.samples)) state.invalid = true
        else played[e.segment] = n
        check()
      }
    }
    return send.call(this,raw)
  }
  const start = AudioBufferSourceNode.prototype.start
  AudioBufferSourceNode.prototype.start = function(...args) {
    const result = start.apply(this,args)
    if (!request || !frames.length) return result
    const f = frames[scheduled.length], b = this.buffer
    if (!f || !b || b.length !== f.samples || b.sampleRate !== f.rate ||
        (context && context !== this.context)) { state.invalid = true; return result }
    const channel = b.getChannelData(0), pcm = new Int16Array(f.bytes.buffer, f.bytes.byteOffset, f.samples)
    for (let i=0;i<pcm.length;i++) {
      if (Math.abs(channel[i]*32768-pcm[i]) > 1.1) { state.invalid = true; return result }
    }
    context = this.context
    scheduled.push({...f, start:Math.max(args[0] ?? context.currentTime,context.currentTime)})
    return result
  }
  setInterval(check, 20)
  window.qualitySnapshot = () => {
    check()
    const stamp = context?.getOutputTimestamp()
    if (state.invalid || !counted || !stamp?.performanceTime) return undefined
    const segments = scheduled.map(({bytes,...f},i) => ({...f,played:played[i]}))
    return {complete:true, sound:segments.some(f => {
      const bytes = Uint8Array.from(atob(f.pcm),c=>c.charCodeAt(0))
      return new Int16Array(bytes.buffer).some(x=>Math.abs(x)>328)
    }), origin:stamp.performanceTime-stamp.contextTime*1000, segments}
  }
})()
`

export function qualityOffline(flag:string, input:unknown = {}) {
  const root = fileURLToPath(new URL('../../../', import.meta.url))
  const python = flag === '--acoustic' ? join(root,'services/voice-input/.venv/bin/python') : join(root,'.venv/bin/python')
  return JSON.parse(execFileSync(python,
    [join(root,'scripts/course-pilot/latency_quality.py'),flag], {
      cwd:root, input:JSON.stringify(input), encoding:'utf8', maxBuffer:32*1024*1024,
      env:{...process.env,COURSE_PILOT_ASR:'turbo',HF_HUB_OFFLINE:'1',TRANSFORMERS_OFFLINE:'1'},
      stdio:['pipe','pipe','pipe'],timeout:180000,
    }))
}

export function qualityClaim(directory:string, name:string) {
  const fd = openSync(join(directory,name),'wx',0o600)
  try { fsyncSync(fd) } finally { closeSync(fd) }
  const dir = openSync(directory,'r')
  try { fsyncSync(dir) } finally { closeSync(dir) }
}

function qualityLedger(directory:string) {
  const path = realpathSync(join(directory,'cost.sqlite'))
  assert.equal(path,realpathSync(join(homedir(),'.local/share/persea-tts-pilot/cost.sqlite')))
  return new DatabaseSync(path,{readOnly:true})
}
function totalUsage(db:DatabaseSync) {
  const window = db.prepare('SELECT * FROM billing_window ORDER BY seq DESC LIMIT 1').get()
  if (window) {
    const tail = db.prepare(`SELECT count(*) AS n,coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0) AS spent
      FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal) WHERE d.rowid>? AND d.state!='unsent'`).get(window.through_id)!
    return {n:Number(window.covered)+Number(tail.n),
      spent:Number(window.router_micro)+Number(window.xai_bound)+Number(tail.spent)}
  }
  const row = db.prepare("SELECT count(*) AS n,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent'").get()!
  return {n:Number(row.n),spent:Number(row.spent)}
}
// The product's phrase splitter gives the maximum number of dispatches for
// this exact response. Refuse an over-budget response without modifying it.
export function qualityBudget(text:string, plays:number, profile:string, spentBefore:number) {
  const directory = process.env.COURSES_TTS_DIRECTORY!
  const caps = JSON.parse(process.env.COURSES_QUALITY_VOICE_CAPS || '{}') as Record<string,number>
  const config = JSON.parse(readFileSync(join(directory,'pilot.json'),'utf8'))
  const tariff = config.profiles[profile]
  const count = spokenPhrases(text).filter(p=>p.text.trim()).length * plays
  if (!['G','X','F','L'].includes(profile) || count > 8 * plays || !Number.isSafeInteger(plays) || plays < 1 ||
      !Number.isSafeInteger(caps[profile]) || caps[profile] < 0 || count < 1) return false
  if (profile === 'L') return true
  if (!tariff || count+spentBefore > caps[profile]) return false
  const db = qualityLedger(directory)
  try {
    const route = db.prepare("SELECT count(*) AS n,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent' AND route=?").get(profile)!
    const all = totalUsage(db)
    const hold = count * tariff.perRequest
    return Number.isSafeInteger(hold) && hold >= 0 && Number(route.n)+count <= tariff.requests &&
      Number(route.spent)+hold <= tariff.microUsd && Number(all.n)+count <= config.requests &&
      Number(all.spent)+hold <= Math.min(10000000,config.total)
  } finally { db.close() }
}

export function qualityModelBudget(route:'tutor'|'grader', count:number, prior:number) {
  const directory = process.env.COURSES_TTS_DIRECTORY!
  const caps = JSON.parse(process.env.COURSES_QUALITY_MODEL_CAPS || '{}') as Record<string,number>
  const config = JSON.parse(readFileSync(join(directory,'pilot.json'),'utf8'))
  const tariff = config[route]
  if (!tariff || !Number.isSafeInteger(caps[route]) || caps[route] < 0 ||
      !Number.isSafeInteger(count) || count < 0 || !Number.isSafeInteger(prior) || prior < 0 ||
      !Number.isSafeInteger(prior+count) || prior+count > caps[route]) return false
  const db = qualityLedger(directory)
  try {
    const r = db.prepare("SELECT count(*) AS n,coalesce(sum(coalesce(actual,reserve)),0) AS spent FROM dispatch WHERE state!='unsent' AND route=?").get(route)!
    const a = totalUsage(db)
    const hold = count * tariff.perRequest
    return Number.isSafeInteger(hold) && hold >= 0 && Number(r.n)+count <= tariff.requests &&
      Number(r.spent)+hold <= tariff.microUsd && Number(a.n)+count <= config.requests &&
      Number(a.spent)+hold <= Math.min(10000000,config.total)
  } finally { db.close() }
}

export function qualityEndpoint() {
  const env = process.env
  const endpoint = latencyEndpoint()
  assert(endpoint && (endpoint.arm === 'A' || endpoint.arm === 'D'))
  assert(env.COURSES_TTS_PILOT === 'synthetic' && env.COURSES_QUALITY_APPROVED === '1')
  const directory = resolve(env.COURSES_TTS_DIRECTORY ?? '')
  assert.equal(directory, resolve(homedir(), '.local/share/persea-tts-pilot/ll5', qualityCampaign(endpoint.arm, env)))
  assert(statSync(join(directory, 'control.sock')).isSocket())
  assert(env.COURSES_ENGINE === 'reference' || env.COURSES_ENGINE === 'deeptutor')
  return endpoint
}

type Outcome = {check:string; outcome:string; layer?:string; acoustic?:string; needsListening?:boolean;
  text?:boolean; cursor?:boolean; meaning?:boolean; nextStep?:boolean; source?:boolean; edited?:boolean; single?:boolean; samples?:{id:string;group:string}[]; positions?:number[]}
type Snapshot = {complete:boolean;sound:boolean;origin:number;
  segments:{playback:string;delivery:string;segment:number;samples:number;played:number;rate:number;start:number;pcm:string}[]}
type Case = {id:string;answer?:string;draft?:string;shownExample?:boolean;credit:string[];criteria:Record<string,string>}
const cases = () => {
  const path = new URL('../../../KnowledgeBase/SDD/changes/archive/2026-12-22-persea-courses-memory-voice/inputs/a1-v1.json',import.meta.url)
  const rows = JSON.parse(readFileSync(path,'utf8')).cases as Case[]
  return new Map(rows.map(c=>[c.id,c]))
}
function claimId(value:unknown): asserts value is string {
  assert(typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value))
}
function anchor(text:string, pattern:RegExp) {
  const all = [...text.matchAll(/[A-Za-zА-Яа-яЁё]+/gu)].map(m=>m[0])
  const matches = all.filter(w=>pattern.test(w))
  if (!matches.length || all.filter(w=>w.toLowerCase()===matches[0].toLowerCase()).length !== 1)
    throw Error('Unregistered anchor')
  return matches[0]
}

async function main() {
  const mode = process.argv[2]
  assert(['draft','long','pedagogy','c7'].includes(mode))
  const env = process.env
  qualityEndpoint()
  qualityOffline('--guard')
  const profile = env.PILOT_VOICE ?? ''
  const lesson = env.PILOT_QUALITY_LESSON ?? ''
  const submission = env.PILOT_QUALITY_MODE ?? ''
  assert(/^[LGXF]$/.test(profile) && ['cafe','hotel'].includes(lesson) &&
    ['review','auto'].includes(submission))
  const protocol = qualityOffline('--protocol')
  const item = env.PILOT_QUALITY_ITEM ?? ''
  const corpus = qualityCorpus()
  const group = env.PILOT_QUALITY_CASE ?? ''
  if (mode === 'long') {
    assert(corpus.some(c=>c.id===item) && item.endsWith('-1'))
    assert(env.COURSES_ENGINE==='reference' && submission==='review' && lesson==='cafe')
  }
  if (mode === 'pedagogy') assert(submission==='review' && lesson==='cafe')
  if (mode === 'c7') assert(Object.hasOwn(protocol.c7,group) && protocol.c7[group].lessons.includes(lesson))
  const subjectCount = mode === 'c7' && ['A04_A11','A06_A07','A01_T'].includes(group) ? 2 : 1
  const subjects:unknown = JSON.parse(env.PILOT_QUALITY_SUBJECTS || 'null')
  assert(Array.isArray(subjects) && subjects.length === subjectCount && new Set(subjects).size === subjectCount)
  const slots:string[] = []
  for (let i=0;i<subjectCount;i++) {
    claimId(subjects[i]); verifyLatencyFixture(subjects[i])
    const slot = env['PILOT_SLOT_'+(i+1)]
    claimId(slot); slots.push(slot)
  }
  assert(new Set([...subjects,...slots]).size === subjectCount*2)
  const subjectIds = subjects as string[]
  // A crash consumes the whole allocation. A new operator plan is required.
  const directory = env.COURSES_TTS_DIRECTORY!
  for (const s of subjects) qualityClaim(directory,'quality-subject-'+s+'.used')
  for (const slot of slots) qualityClaim(directory,'quality-slot-'+slot+'.used')
  let tutorUsed = 0, graderUsed = 0, voiceUsed = 0
  const model = (route:'tutor'|'grader', n:number) => {
    if (env.COURSES_ENGINE === 'reference') return
    const prior = route==='tutor' ? tutorUsed : graderUsed
    if (!qualityModelBudget(route,n,prior)) throw Error('Model budget')
    if (route==='tutor') tutorUsed += n
    else graderUsed += n
  }
  const voice = (text:string) => {
    const n = spokenPhrases(text).filter(p=>p.text.trim()).length
    if (text.length > 1200 || !qualityBudget(text,1,profile,voiceUsed)) throw Error('Voice budget')
    voiceUsed += n
  }
  // The T branch uses the same local synthetic input as the C7 baseline.
  let temp:string | undefined
  let args = ['--autoplay-policy=no-user-gesture-required']
  if (mode==='c7' && group==='A01_T') {
    assert(env.STT_PROVIDER === 'whisper-mlx' && env.HF_HUB_OFFLINE === '1')
    const {mkdtempSync,rmSync} = await import('node:fs')
    const {tmpdir} = await import('node:os')
    const {microphone} = await import('./live-fixtures.ts')
    temp = mkdtempSync(join(tmpdir(),'quality-mic-'))
    args.push('--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream',
      '--use-file-for-fake-audio-capture='+microphone(temp,false,1100,'T.').path)
  }
  const {rmSync} = await import('node:fs')
  const browser = await chromium.launch({channel:env.CHROME_CHANNEL || 'chrome',
    ignoreDefaultArgs:['--mute-audio'],args})
  const outcomes:Outcome[] = []
  type SetupEvent = {index:number; stage:string; ms:number; route?:string; status?:number; duration?:number}
  const setup:SetupEvent[] = []
  const markSetup = (index:number, stage:string, ms:number, route?:string, status?:number, duration?:number) => {
    if (setup.length < 100) setup.push({index,stage,ms:Math.round(ms),...(route ? {route,status,duration} : {})})
  }
  const samples = new Map<string,{id:string;group:string}[]>()
  const positions = new Map<string,number[]>()
  function position(check:string, result:{state:string;wordPositionMs?:number}) {
    if (result.state === 'confirmed' && Number.isFinite(result.wordPositionMs))
      positions.set(check,[...(positions.get(check) ?? []),result.wordPositionMs!])
  }
  function disputed(check:string, snapshot:Snapshot, text:string) {
    if (env.COURSES_QUALITY_SAMPLES !== '1') return
    const sample = qualityOffline('--sample',{...snapshot,expected:text,profile}) as {id:string;group:string} | null
    if (sample) samples.set(check,[...(samples.get(check) ?? []),sample])
  }
  const fixture = cases()
  const click = (page:import('playwright').Page, name:string) =>
    page.getByRole('button',{name,exact:true}).click()
  async function open(index:number) {
    const started=performance.now()
    const mark=(stage:string)=>markSetup(index,stage,performance.now()-started)
    mark('page')
    const page = await browser.newPage()
    // Match the live-dialogue setup allowance. Subsequent operations retain
    // the shorter per-operation deadline.
    page.setDefaultTimeout(300000)
    let preparing=true
    const requests=new WeakMap<object,number>()
    page.on('request',r=>requests.set(r,performance.now()))
    page.on('response',r=>{
      if (!preparing) return
      const url=new URL(r.url())
      if (url.origin!==env.COURSES_ORIGIN || !url.pathname.startsWith('/v1/courses/')) return
      const path=url.pathname.slice('/v1/courses/'.length)
      const route=path==='session'?'session':path==='enrollments'?'enrollments':
        /^enrollments\/[^/]+$/.test(path)?'enrollment':
        /^enrollments\/[^/]+\/actions$/.test(path)?'actions':
        /^enrollments\/[^/]+\/lesson(?:\/[^/]+)?$/.test(path)?'lesson':
        /^enrollments\/[^/]+\/deliveries\/[^/]+\/ack$/.test(path)?'ack':'other'
      markSetup(index,'response',performance.now()-started,route,r.status(),
        Math.round(performance.now()-(requests.get(r.request()) ?? performance.now())))
    })
    await page.addInitScript({content:qualityCaptureScript})
    const binding = await bindTts(page,index+1)
    mark('navigate')
    await page.goto(env.COURSES_ORIGIN!)
    mark('login')
    await loginRegistered(page,learner([],subjectIds[index]))
    mark('catalog')
    const { editionId, enrollment } = await selectRegisteredCourse(page,()=>mark('enroll'))
    mark('binding')
    verifyBinding(enrollment,subjectIds[index])
    model('grader',4) // Initial native prepareTask in DeepTutor.
    await click(page,'Начать')
    mark('input')
    await page.locator('textarea:enabled').waitFor()
    await checkEnrollment(page,enrollment,editionId,'cafe')
    mark('mode')
    if (submission==='auto') await click(page,'Автоматически')
    else await click(page,'С проверкой')
    assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'),'false')
    if (lesson==='hotel' && mode!=='draft') {
      mark('hotel')
      await grade(page,enrollment,'A02',false)
      model('grader',4) // next card preparation
      await click(page,'Дальше')
      await page.locator('textarea:enabled').waitFor()
    }
    await checkEnrollment(page,enrollment,editionId,lesson==='hotel' && mode!=='draft' ? 'hotel' : 'cafe')
    mark('ready')
    preparing=false
    page.setDefaultTimeout(45000)
    return {page,enrollment,binding}
  }
  async function progress(page:import('playwright').Page, eid:string) {
    const r = await page.request.get(env.COURSES_ORIGIN+'/v1/courses/enrollments/'+eid+'/progress')
    assert(r.ok())
    return await r.json() as DTO['Progress']
  }
  async function heard(page:import('playwright').Page, binding:Awaited<ReturnType<typeof bindTts>>,
      text:string, first:string, delivery:string, action:string, check:string) {
    voice(text)
    const before = await page.evaluate(()=>Reflect.get(window,'qualityCapture').completed as number)
    await click(page,action)
    await page.waitForFunction(n=>{
      const state = Reflect.get(window,'qualityCapture')
      return state.invalid || state.completed > n
    },before,{timeout:90000})
    assert(binding?.()?.profile === profile)
    const snapshot = await page.evaluate(()=>Reflect.get(window,'qualitySnapshot')?.() as Snapshot | undefined)
    if (!snapshot || !snapshot.complete || !snapshot.sound ||
        snapshot.segments.some(s=>s.delivery!==delivery)) throw Error('Delivery evidence')
    const result = qualityOffline('--acoustic',{...snapshot,expected:text,first}) as {state:string;wordPositionMs?:number}
    if (result.state === 'delivery_unknown') throw Error('Delivery evidence')
    position(check,result)
    disputed(check,snapshot,text)
    if (result.state !== 'confirmed') return false
    return true
  }
  async function heardFeedback(page:import('playwright').Page,
      binding:Awaited<ReturnType<typeof bindTts>>, text:string, first:string, check:string) {
    voice(text)
    const before = await page.evaluate(()=>Reflect.get(window,'qualityCapture').completed as number)
    const pending = page.waitForResponse(r=>r.ok() && r.url().endsWith('/feedback-deliveries'))
    await page.getByTestId('replay-feedback').click()
    const d = await (await pending).json() as DTO['FeedbackDelivery']
    assert.equal(normalized(d.parts.map(p=>p.text).join(' ')),normalized(text))
    await page.waitForFunction(n=>Reflect.get(window,'qualityCapture').invalid ||
      Reflect.get(window,'qualityCapture').completed > n,before,{timeout:90000})
    assert(binding?.()?.profile === profile)
    const snap = await page.evaluate(()=>Reflect.get(window,'qualitySnapshot')?.() as Snapshot | undefined)
    assert(snap?.complete && snap.sound && snap.segments.every(s=>s.delivery===d.deliveryId))
    const result = qualityOffline('--acoustic',{...snap,expected:text,first})
    if (result.state === 'delivery_unknown') throw Error('Delivery evidence')
    position(check,result)
    disputed(check,snap,text)
    if (result.state !== 'confirmed') return false
    return true
  }
  async function grade(page:import('playwright').Page, eid:string, id:string, speak:boolean,
      binding?:Awaited<ReturnType<typeof bindTts>>, check=id) {
    const c = fixture.get(id)!
    assert(c)
    // Help may itself be spoken if auto-speech was enabled. Quality uses
    // explicit, separately budgeted feedback replays only.
    assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'), 'false')
    const previous = (await progress(page,eid)).attempts.length
    if (c.shownExample) {
      await click(page,'Подсказка')
      await page.getByText('Can I have tea, please?',{exact:true}).waitFor()
      assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'), 'false')
    }
    model('grader',4)
    if (c.draft) await page.getByLabel('Ваш ответ').fill(c.draft)
    if (c.answer) {
      await page.getByLabel('Ваш ответ').fill(c.answer)
      await click(page,'Отправить')
    } else await click(page,'Пропустить')
    await waitGradeResult(page,eid,c.answer ? 'confirmed' : 'skipped')
    const p = await progress(page,eid)
    assert.equal(p.attempts.length,previous+1)
    const a = p.attempts.at(-1)!
    assert.deepEqual(a.result?.credit.slice().sort(),c.credit.slice().sort())
    assert.deepEqual(a.result?.criteria,c.criteria)
    assert.equal(a.result?.assistance,c.shownExample?'example':'none')
    if (speak) {
      const feedback = page.getByTestId('teacher-feedback')
      await feedback.waitFor()
      const text = await feedback.innerText()
      const patterns:Record<string,RegExp> = {
        A04:/образцом/i,A11:/самостоятельно/i,A06:/вежливая/i,A07:/количество/i,
        A01:/напиток/i,repeat:/начни/i,
      }
      assert(patterns[id] && patterns[id].test(text))
      if (id==='A04') assert(/с образцом.*без образца/i.test(text))
      if (id==='A11') assert(/самостоятельно/i.test(text) && !/с образцом/i.test(text))
      if (id==='A06') assert(/сверь количество/i.test(text) && !/два полотенца/i.test(text))
      if (id==='A07') assert(!/сверь количество/i.test(text))
      return await heardFeedback(page,binding,text,anchor(text,patterns[id]),check)
    }
    return true
  }
  async function message(ctx:Awaited<ReturnType<typeof open>>, prompt:string, pattern:RegExp, first:RegExp,
      check:string, repeat?:string, forbidden?:RegExp) {
    const {page,binding} = ctx
    model('tutor',2)
    await page.getByLabel('Личное сообщение').or(page.getByLabel('Реплика в роли')).fill(prompt)
    const pending = page.waitForResponse(r=>r.url().endsWith('/messages') && r.request().method()==='POST')
    await click(page,'Отправить')
    const response = await pending
    if (!response.ok()) throw Error('Model response')
    const reply = await response.json() as DTO['MessageReply']
    await page.locator('#reply-'+reply.messageId).waitFor()
    const text = await page.locator('#reply-'+reply.messageId).innerText()
    if (reply.memoryState !== 'ready') throw Error('Memory evidence')
    if (text!==reply.text || !pattern.test(text) || forbidden?.test(text) ||
        (repeat!==undefined && normalized(text)!==normalized(repeat))) throw Error('Model meaning')
    const ok = await heard(page,binding,text,anchor(text,first),reply.messageId,'Озвучить',check)
    return {text,ok}
  }
  try {
    if (mode==='long') {
      const ctx = await open(0)
      const source = corpus.find(c=>c.id===item)!
      const row = item.slice(0,2), spec = protocol.corpus[row]
      model('tutor',2)
      await click(ctx.page,'Лично')
      await ctx.page.getByLabel('Личное сообщение').fill('Прочитай дословно следующий текст, без вступления и дополнений: '+source.text)
      const pending = ctx.page.waitForResponse(r=>r.url().endsWith('/messages') && r.request().method()==='POST')
      await click(ctx.page,'Отправить')
      const r = await pending
      if (!r.ok()) throw Error('Model response')
      const reply = await r.json() as DTO['MessageReply']
      if (normalized(reply.text)!==normalized(source.text)) throw Error('Model changed source')
      await ctx.page.locator('#reply-'+reply.messageId).waitFor()
      assert.equal(normalized(await ctx.page.locator('#reply-'+reply.messageId).innerText()),normalized(reply.text))
      // One model response, two independently authorized output cursors.
      for (const pass of [1,2]) {
        const check = 'long:'+item.slice(0,2)+'-'+pass
        const ok = await heard(ctx.page,ctx.binding,reply.text,spec.word,reply.messageId,'Озвучить',check)
        outcomes.push({check,outcome:ok?'pass':'open',text:true,cursor:true,
          acoustic:ok?'confirmed':'measurement_unknown',meaning:true,nextStep:true,source:true,needsListening:!ok,
          samples:samples.get(check),positions:positions.get(check)})
      }
    } else if (mode==='pedagogy') {
      const ctx = await open(0)
      await click(ctx.page,'Лично')
      const first = await message(ctx,
        'Подробно объясни по-русски, как вежливо попросить два полотенца по-английски. Объясни и форму просьбы, и множественное число, затем дай пример.',
        /^(?=[\s\S]*(?:вежлив|please))(?=[\s\S]*(?:множествен|plural))(?=[\s\S]*two towels)/i,/вежлив(?:ая|о|ости|ую)?|please/i,'explain')
      if (!/вежлив|please/i.test(first.text) || !/множествен|plural/i.test(first.text) ||
          !/two towels/i.test(first.text)) throw Error('Incomplete explanation')
      const repeat = await message(ctx,'Повтори предыдущее объяснение дословно, ничего не меняя.',
        /./,/вежлив(?:ая|о|ости|ую)?|please/i,'repeat',first.text)
      const different = await message(ctx,'Дай другой пример той же вежливой просьбы с количеством, не повторяй предыдущий.',
        /\b(?:Could|Can|May) I (?:have|get)\b/i,/could|can|may/i,'different')
      const example = (t:string)=>t.match(/(?:Could|Can|May) I (?:have|get) [^.!?]+[.!?]/i)?.[0]
      if (!example(different.text) || example(different.text)===example(first.text)) throw Error('Repeated example')
      outcomes.push({check:'pedagogy',outcome:first.ok&&repeat.ok&&different.ok?'pass':'open',
        text:true,cursor:true,acoustic:first.ok&&repeat.ok&&different.ok?'confirmed':'measurement_unknown',
        meaning:true,nextStep:true,source:true,needsListening:!(first.ok&&repeat.ok&&different.ok),
        samples:['explain','repeat','different'].flatMap(k=>samples.get(k) ?? []),
        positions:['explain','repeat','different'].flatMap(k=>positions.get(k) ?? [])})
    } else if (mode==='c7') {
      let ok = true
      const a = await open(0)
      if (group==='A04_A11') {
        ok = await grade(a.page,a.enrollment,'A04',true,a.binding,group) && ok
        const b = await open(1)
        ok = await grade(b.page,b.enrollment,'A11',true,b.binding,group) && ok
      } else if (group==='A06_A07') {
        ok = await grade(a.page,a.enrollment,'A06',true,a.binding,group) && ok
        const b = await open(1)
        ok = await grade(b.page,b.enrollment,'A07',true,b.binding,group) && ok
      } else if (group==='A01_T') {
        ok = await grade(a.page,a.enrollment,'A01',true,a.binding,group) && ok
        const b = await open(1)
        if (submission==='auto') {
          await click(b.page,'Говорить')
          await b.page.getByText('Микрофон включён').waitFor()
          await b.page.getByText('Микрофон выключен').waitFor()
          assert(/^T[.?!]?$/i.test(await b.page.getByLabel('Ваш ответ').inputValue()))
          assert.equal((await progress(b.page,b.enrollment)).attempts.length,0)
        } else {
          await click(b.page,'Говорить')
          await b.page.waitForFunction(()=>/^T[.?!]?$/i.test(document.querySelector('textarea')?.value||''))
          assert.equal((await progress(b.page,b.enrollment)).attempts.length,0)
        }
        ok = await grade(b.page,b.enrollment,'A01',true,b.binding,group) && ok
        model('grader',4) // next card preparation
        await click(b.page,'Дальше')
        // A different attempt and different advice after a repeated error.
        model('grader',4)
        await b.page.getByLabel('Ваш ответ').fill('Water.')
        await click(b.page,'Отправить')
        await waitGradeResult(b.page,b.enrollment)
        const advice = await b.page.getByTestId('teacher-feedback').innerText()
        assert(/начни с вопроса/i.test(advice))
        ok = await heardFeedback(b.page,b.binding,advice,anchor(advice,/начни/i),group) && ok
      } else if (group==='P3_P4') {
        await click(a.page,'Лично')
        const p1 = await message(a,'После задания пообещай мне один пример о погоде. Сейчас только подтверди договорённость.',
          /один.*пример/i,/один/i,group)
        const p3 = await message(a,'Поменяем план. После проверки дай два коротких примера о погоде вместо одного. Договорились?',
          /два.*примера/i,/два/i,group)
        await click(a.page,'Задание')
        const current = lesson==='hotel' ? 'A07' : 'A02'
        ok = await grade(a.page,a.enrollment,current,false) && ok
        await click(a.page,'Лично')
        const first = await message(a,'Задание закончено, приведи первый обещанный пример.',/./,/погод|weather|sun|rain|cold|warm/i,group)
        const repeat = await message(a,'Повтори тот же пример дословно, пожалуйста.',/./,/погод|weather|sun|rain|cold|warm/i,group,first.text)
        await click(a.page,'Задание')
        await click(a.page,'В роли')
        const role = await message(a,'I am checking in. What do I need?',/[a-z]{3,}/i,/пример|обещ|promise|example|weather|Maple|Alice/i,group)
        await click(a.page,'Лично')
        const second = await message(a,'А теперь дай второй, другой пример.',/./,/погод|weather|sun|rain|cold|warm/i,group)
        assert.notEqual(normalized(first.text),normalized(second.text))
        ok = ok && [p1,p3,first,repeat,role,second].every(r=>r.ok)
      } else throw Error('Unknown C7')
      outcomes.push({check:'C7:'+group,outcome:ok?'pass':'open',text:true,cursor:true,
        acoustic:ok?'confirmed':'measurement_unknown',meaning:true,nextStep:true,source:true,needsListening:!ok,
          samples:samples.get(group),positions:positions.get(group)})
    } else {
      const ctx = await open(0)
      assert.equal(lesson,'cafe')
      okDraft: {
        model('grader',4)
        await ctx.page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
        await click(ctx.page,'Отправить')
        await waitGradeResult(ctx.page,ctx.enrollment)
        model('grader',4) // next card preparation
        await click(ctx.page,'Дальше')
        await ctx.page.getByLabel('Ваш ответ').fill('Can I have one towel?')
        await ctx.page.getByLabel('Ваш ответ').fill('Can I have two towels, please?')
        assert.equal((await progress(ctx.page,ctx.enrollment)).attempts.length,1)
        const request = ctx.page.waitForRequest(r=>r.method()==='POST' && r.url().includes('/submissions'))
        await grade(ctx.page,ctx.enrollment,'A07',false)
        assert.equal((await request).postDataJSON().text,'Can I have two towels, please?')
        assert.equal((await progress(ctx.page,ctx.enrollment)).attempts.length,2)
        break okDraft
      }
      outcomes.push({check:'draft',outcome:'pass',text:true,source:true,edited:true,single:true})
    }
  } catch (e) {
    const message = e instanceof Error ? e.message : ''
    const modelFailure = /Model changed source|Model meaning|Incomplete explanation|Repeated example/.test(message)
    const layer = /budget/i.test(message) ? 'budget' : modelFailure ? 'model' :
      /Delivery|audio|Timeout/i.test(message) ? 'delivery' : 'measurement'
    outcomes.push({check:mode==='c7'?'C7:'+group:mode==='long'?'long:'+item:mode,
      outcome:modelFailure?'fail':'open',layer,needsListening:false})
    process.exitCode = 1
  } finally {
    await browser.close()
    if (temp) rmSync(temp,{recursive:true,force:true})
    console.log(JSON.stringify({version:env.LATENCY_ARM,engine:env.COURSES_ENGINE,mode:submission,profile,lesson,
        setup,rows:outcomes.map(r=>({version:env.LATENCY_ARM,engine:env.COURSES_ENGINE,mode:submission,
          profile,lesson,kind:mode==='draft'?'draft':'voice',...r}))}))
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  main().catch(()=>{console.error('AT-04 refused or incomplete'); process.exitCode=1})
