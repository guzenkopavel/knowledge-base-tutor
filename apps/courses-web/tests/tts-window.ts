// T06. Only synthetic, isolated accounts. No writes to derived facts or summaries.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { DatabaseSync } from 'node:sqlite'
import { join } from 'node:path'
import { chromium } from 'playwright'
import { learner } from './live-fixtures.ts'
import { dialogueProbe } from './live-content.ts'
import { bindTts, selectVoice } from './tts-operator.ts'

const e = process.env
const from = e.PILOT_VOICE!,
  to = process.argv[2],
  subject = e.PILOT_NEW_SUBJECT!,
  directory = e.COURSES_TTS_DIRECTORY!
assert(e.COURSES_TTS_ISOLATED === '1' && e.COURSES_MV_TEST === '1' && e.COURSES_ENGINE === 'deeptutor')
assert(e.COURSES_ORIGIN === 'http://127.0.0.1:18850' && ['LG', 'GX', 'XF', 'FL'].includes(from + to))
const target = new URL(e.COURSES_DSN!)
assert(target.hostname === '127.0.0.1' && target.port === '19549' && /^[a-f0-9-]{36}$/.test(subject))
const db = new DatabaseSync(join(directory, 'cost.sqlite'), { readOnly: true })
db.exec('PRAGMA busy_timeout=2000')
const sends = db.prepare("SELECT route FROM dispatch WHERE slot=? AND state NOT IN ('reserved','unsent')")
function summary() {
  const out = execFileSync(
    'docker',
    [
      'exec',
      '-i',
      'persea-tts-pg',
      'psql',
      '-XAtq',
      '-v',
      'ON_ERROR_STOP=1',
      '-U',
      'postgres',
      '-d',
      'companion_memory',
    ],
    {
      input: `BEGIN READ ONLY;
      SELECT count(*) FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
      WHERE w.app_id='a' AND w.tenant_id='demo' AND w.user_id='${subject}'
      AND r.status='summarized' AND r.consolidation_operation IS NOT NULL AND r.summary_operation IS NOT NULL
      AND (SELECT count(*) FROM memory_engine_window_members m WHERE m.window_id=w.window_id)=4;
      COMMIT;`,
      encoding: 'utf8',
      stdio: 'pipe',
      timeout: 5000,
    },
  )
  assert(/^\d+$/.test(out.trim()))
  return Number(out)
}
const probe = dialogueProbe(true, false)
let stage = 'seed',
  call = '',
  connections = 0,
  windows = 0,
  ends = 0,
  failed = false,
  pcm = 0,
  played = 0,
  delivery = ''
const results: { profile: string; samples: number; dispatches: number }[] = []
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const token = learner(probe.setup)
  const page = await browser.newPage()
  page.setDefaultTimeout(35000)
  const binding = await bindTts(page, 1, {
    sent(raw) {
      if (typeof raw !== 'string') return
      const ev = JSON.parse(raw)
      if (ev.type === 'course.v2.played') played += ev.playedSamples
    },
    received(raw) {
      const ev = JSON.parse(String(raw))
      if (ev.type === 'course.v2.ready') {
        connections++
        call = ev.callId
      }
      if (ev.type === 'course.v2.audio') {
        if (ev.sampleRate !== 24000 || ev.deliveryId !== delivery) failed = true
        pcm += Buffer.byteLength(ev.pcm, 'base64') / 2
      }
      if (ev.type === 'course.v2.audioEnd') ends++
      if (['course.v2.error', 'course.v2.interrupted'].includes(ev.type)) failed = true
    },
  })
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  stage = 'login'
  await page.goto(e.COURSES_ORIGIN)
  await page.getByLabel('Ключ доступа').fill(token)
  await click('Войти')
  await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
  await click('Начать')
  await page.locator('textarea:enabled').waitFor()
  await click('Лично')
  assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'), 'false')
  const ask = async (question: string) => {
    await page.getByLabel('Личное сообщение').fill(question)
    const posted = page.waitForResponse((r) => r.url().endsWith('/messages'))
    await click('Отправить')
    const response = await posted
    if (!response.ok()) stage += '-' + response.status()
    assert(response.ok())
    const body = await response.json()
    await page.locator('#reply-' + body.messageId).waitFor()
    delivery = body.messageId
    return body.text as string
  }
  const speak = async (profile: string, slot?: string) => {
    const n = ends
    pcm = played = 0
    await click('Озвучить')
    const start = Date.now()
    while (ends === n || played < pcm) {
      assert(!failed && Date.now() - start < 20000)
      await page.waitForTimeout(40)
    }
    await page.waitForTimeout(400)
    assert(!failed && connections === 1 && binding?.() && ends === n + 1 && pcm === played && pcm > 0)
    const routes = sends.all(slot ?? binding!()!.slot).map((row) => row.route)
    assert.deepEqual(routes, profile === 'L' ? [] : [profile])
    results.push({ profile, samples: pcm, dispatches: routes.length })
  }
  stage = 'before'
  assert.match(await ask(probe.question), new RegExp(probe.pattern, 'i'))
  assert.equal(summary(), 0)
  stage = 'first-playback'
  await speak(from)
  stage = 'fourth-turn'
  await ask('I practise before lunch. Reply with a brief acknowledgement.')
  stage = 'summary'
  for (let i = 0; i < 80; i++) {
    windows = summary()
    if (windows) break
    await page.waitForTimeout(2000)
  }
  assert(windows > 0)
  stage = 'voice-change'
  const slot = randomUUID()
  await selectVoice(directory, call, slot, 1, to)
  stage = 'after'
  assert.match(await ask(probe.question), new RegExp(probe.pattern, 'i'))
  stage = 'second-playback'
  await speak(to, slot)
  stage = 'ok'
} catch (error) {
  if (error instanceof Error) console.error(error.name, (error as NodeJS.ErrnoException).code)
  process.exitCode = 1
} finally {
  console.log(JSON.stringify({ from, to, stage, connections, windows, ends, failed, results }))
  await browser.close()
  db.close()
}
