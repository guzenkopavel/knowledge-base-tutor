/** Cross-version test. Swap static files only, retaining the real server security policy and transports. */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync, mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { homedir, tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import type { DTO } from '@persea/courses-contracts'
import { learner, verifyBinding, microphone } from './live-fixtures.ts'

const root = fileURLToPath(new URL('../../../', import.meta.url))
const { COURSES_ORIGIN: origin, COURSES_MV_TEST, COURSES_ENGINE: engine } = process.env
const oldServer = origin === 'http://127.0.0.1:18750'
const db = new URL(process.env.COURSES_DSN!)
assert(COURSES_MV_TEST === '1' && (oldServer || origin === 'http://127.0.0.1:18850'))
const isolated = process.env.COURSES_TTS_ISOLATED === '1'
if (isolated) assert(!oldServer && process.env.PILOT_VOICE === 'L')
assert(db.hostname === '127.0.0.1' && db.port === (isolated ? '19549' : oldServer ? '18749' : '18849'))
assert(engine === 'reference' || engine === 'deeptutor')
const baseline = join(homedir(), '.local/share/persea-live-dialogue/source')
const dist = join(oldServer ? root : baseline, 'apps/courses-web/dist')
const index = readFileSync(join(dist, 'index.html'))
const entry = index.toString().match(/src="(\/assets\/index-[\w-]+\.js)"/)?.[1]
assert(entry)
const hash = (data: Buffer) => createHash('sha256').update(data).digest('hex')
const summary = {
  client: oldServer ? 'candidate' : 'base',
  server: oldServer ? 'base' : 'candidate',
  engine,
  bundle: hash(readFileSync(join(dist, entry))),
  entryLoaded: false,
  capabilities404: 0,
  sockets: 0,
  samples: 0,
  played: 0,
  finals: 0,
  attempts: 0,
  reloaded: false,
}
let stage = 'init'
const events: string[] = []
const dir = mkdtempSync(join(tmpdir(), 'course-compat-'))
function audit(eid: string) {
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
import sys,json
from services.courses.storage import connect
eid,heard=json.load(sys.stdin)
with connect() as db:
 assert db.execute("select count(*),count(distinct aid),count(distinct op) from verdicts where eid=%s",(eid,)).fetchone()==(2,2,2)
 assert db.execute("select sum(played),sum(total),count(*) filter(where complete) from delivery_parts where eid=%s",(eid,)).fetchone()==(heard,heard,1)
`,
    ],
    { cwd: root, stdio: 'pipe', input: JSON.stringify([eid, summary.played]) },
  )
}

async function test() {
  assert(entry)
  const token = learner()
  const mic = microphone(dir, true)
  const browser = await chromium.launch({
    channel: 'chrome',
    ignoreDefaultArgs: ['--mute-audio'],
    args: [
      '--use-fake-device-for-media-stream',
      '--use-fake-ui-for-media-stream',
      '--use-file-for-fake-audio-capture=' + mic.path,
    ],
  })
  try {
    const page = await browser.newPage({ permissions: ['microphone'] })
    page.setDefaultTimeout(60000)
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    const heading = (name: string) =>
      page.getByRole('heading', { name, exact: true }).waitFor({ timeout: 300000 })
    let latest: DTO['Progress'] | undefined, eid: string | undefined
    const bad = new Set<string>()
    const cursors = new Map<number, number>()
    const html = await page.request.get(origin!)
    assert(html.ok() && html.headers()['content-security-policy'])
    const original = await html.text()
    const normalize = (text: string) => text.replace(/index-[\w-]+\./g, 'index.')
    assert.equal(normalize(original), normalize(index.toString()))
    assert(!original.includes(entry))
    const styles = index.toString().match(/href="(\/assets\/index-[\w-]+\.css)"/)?.[1]
    assert(styles)
    await page.route(origin + '/assets/*', async (route) => {
      let path = new URL(route.request().url()).pathname
      if (!/^\/assets\/[\w.-]+\.(?:js|css)$/.test(path)) return route.continue()
      if (path.startsWith('/assets/index-')) {
        path = path.endsWith('.js') ? entry : styles
        if (path === entry) summary.entryLoaded = true
      }
      await route.fulfill({ path: join(dist, path) })
    })
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Network.enable')
    cdp.on('Network.webSocketWillSendHandshakeRequest', (e) =>
      events.push('origin-' + (e.request.headers.Origin === origin)),
    )
    cdp.on('Network.webSocketHandshakeResponseReceived', (e) => events.push('response-' + e.response.status))
    page.on('pageerror', () => bad.add('runtime'))
    page.on('response', async (response) => {
      const path = new URL(response.url()).pathname
      if (path.endsWith('/live-capabilities')) {
        if (oldServer && response.status() === 404) summary.capabilities404++
        else bad.add('capabilities')
      }
      if (/\/(live-calls|feedback-deliveries|wait)$/.test(path)) bad.add('v2-http')
      if (!response.ok()) return
      const match = path.match(/\/enrollments\/([^/]+)$/)
      if (match) eid = match[1]
      if (path.endsWith('/progress')) latest = await response.json().catch(() => undefined)
    })
    page.on('websocket', (ws) => {
      if (!ws.url().endsWith('/course.v1')) bad.add('protocol')
      summary.sockets++
      events.push('port-' + new URL(ws.url()).port)
      ws.on('socketerror', () => events.push('socket-error'))
      ws.on('close', () => events.push('socket-close'))
      ws.on('framesent', ({ payload }) => {
        if (typeof payload !== 'string') return
        const event = JSON.parse(payload)
        if (!event.type.startsWith('course.v1.')) bad.add('v2-send')
        else if (/^course\.v1\.[A-Za-z]+$/.test(event.type)) events.push(event.type)
        if (event.type.endsWith('.played')) {
          cursors.set(event.segment, event.playedSamples)
          summary.played = [...cursors.values()].reduce((sum, n) => sum + n, 0)
        }
      })
      ws.on('framereceived', ({ payload }) => {
        if (typeof payload !== 'string') return
        const event = JSON.parse(payload)
        if (!event.type.startsWith('course.v1.')) bad.add('v2-receive')
        else if (/^course\.v1\.[A-Za-z]+$/.test(event.type)) events.push(event.type)
        if (event.type.endsWith('.audio')) summary.samples += Buffer.byteLength(event.pcm, 'base64') / 2
        if (event.type.endsWith('.final')) summary.finals++
        if (event.type.endsWith('.error')) bad.add('voice')
      })
    })
    stage = 'login'
    await page.goto(origin!)
    await page.getByLabel('Ключ доступа').fill(token)
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    stage = 'cafe-text'
    await click('Начать')
    await page.locator('textarea:enabled').waitFor({ timeout: 300000 })
    await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
    await click('Отправить')
    await heading('Результат попытки')
    assert(eid)
    verifyBinding(eid)
    stage = 'hotel-v1-playback'
    await click('Дальше')
    await page.locator('textarea:enabled').waitFor({ timeout: 300000 })
    await page.waitForLoadState('networkidle')
    assert.equal(await page.getByTestId('auto-speak').count(), 0)
    await click('Озвучить')
    stage = 'playing'
    await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor({ timeout: 12000 })
    stage = 'playing-end'
    await page.getByRole('button', { name: 'Озвучить', exact: true }).waitFor()
    await page.waitForTimeout(1800)
    assert(summary.samples > 0 && summary.played === summary.samples)
    stage = 'hotel-v1-input'
    await click('Говорить')
    await page.waitForFunction(() => !!document.querySelector('textarea')?.value)
    assert(/two towels/i.test(await page.getByLabel('Ваш ответ').inputValue()))
    await click('Отправить')
    await heading('Курс завершён')
    stage = 'reload'
    await page.reload()
    await heading('Курс завершён')
    await page.waitForLoadState('networkidle')
    summary.reloaded = true
    stage = 'audit'
    assert(summary.entryLoaded && summary.sockets >= 1 && summary.finals === 1)
    assert(oldServer ? summary.capabilities404 > 0 : summary.capabilities404 === 0)
    assert.equal(latest?.attempts.length, 2)
    assert(latest?.attempts.every((a) => a.state === 'confirmed' && !a.operationId))
    assert.deepEqual(
      latest.attempts.map((a) => a.result?.credit.slice().sort()),
      [['polite-request'], ['polite-request', 'quantity']],
    )
    summary.attempts = latest.attempts.length
    audit(eid)
    if (bad.size) stage = [...bad].join(',')
    assert.equal(bad.size, 0)
    stage = 'passed'
  } finally {
    await browser.close()
  }
}
try {
  await test()
} catch (err) {
  if (err instanceof Error) stage += '-' + err.name
  process.exitCode = 1
} finally {
  rmSync(dir, { recursive: true, force: true })
  console.log(JSON.stringify({ ...summary, stage, events: [...new Set(events)] }))
}
