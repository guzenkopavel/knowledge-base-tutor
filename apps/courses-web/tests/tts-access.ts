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
const mode = process.argv[2]
const directory = e.COURSES_TTS_DIRECTORY!
const switchScope = ['scene', 'agent', 'generation'].includes(mode)
assert(switchScope || ['before', 'waiting', 'first', 'rollback', 'drop', 'repeat'].includes(mode))
assert(
  e.COURSES_TTS_ISOLATED === '1' &&
    e.COURSES_MV_TEST === '1' &&
    e.COURSES_ENGINE === (switchScope ? 'deeptutor' : 'reference'),
)
assert(e.COURSES_ORIGIN === 'http://127.0.0.1:18850' && /^[GXF]$/.test(e.PILOT_VOICE!))
const target = new URL(e.COURSES_DSN!)
assert(target.hostname === '127.0.0.1' && target.port === '19549')
const probe = dialogueProbe(true, false)
const session = randomUUID(),
  source = randomUUID()
const memory = (action: string) =>
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
from datetime import datetime,UTC
from services.courses.companion_client import Companion
from services.courses.storage import uid
import os,sys,json
action,session,source,turns=json.load(sys.stdin)
c=Companion("a","demo",os.environ["PILOT_NEW_SUBJECT"],"tutor",None,session)
if action=="seed":
 for i,text in enumerate(turns):
  c.write(source if i else uid(),uid(),"user",text,datetime.now(UTC).isoformat())
else:
 c.revoke(source)
`,
    ],
    { input: JSON.stringify([action, session, source, probe.setup]), stdio: 'pipe', timeout: 15000 },
  )
const db = new DatabaseSync(join(directory, 'cost.sqlite'), { readOnly: true })
db.exec('PRAGMA busy_timeout=2000')
const query = db.prepare(
  "SELECT count(*) AS n FROM dispatch WHERE slot=? AND state NOT IN ('reserved','unsent')",
)
const browser = await chromium.launch({ channel: 'chrome' })
let stage = 'seed',
  call = '',
  audio = 0,
  end = 0,
  late = 0,
  stops = 0,
  interrupts = 0,
  authorityErrors = 0,
  speaks = 0,
  revoked = false,
  switched = false,
  failed = false
try {
  const token = learner()
  memory('seed')
  const page = await browser.newPage()
  page.setDefaultTimeout(25000)
  let drop: (() => Promise<void>) | undefined
  const bind = await bindTts(page, 1, {
    connected(close) {
      drop = close
    },
    sent(raw) {
      if (JSON.parse(String(raw)).type === 'course.v2.speak') speaks++
    },
    received(raw) {
      const ev = JSON.parse(String(raw))
      if (ev.type === 'course.v2.ready') call = ev.callId
      if (ev.type === 'course.v2.audio') {
        audio++
        if (stops && speaks === 1) late++
        if (mode === 'first' && audio === 1) {
          try {
            memory('revoke')
            revoked = true
          } catch {
            failed = true
          }
        }
      }
      if (ev.type === 'course.v2.audioEnd') end++
      if (ev.type === 'course.v2.interrupted') interrupts++
      if (ev.type === 'course.v2.error' && ev.code === 'authority' && !ev.requestId) authorityErrors++
      if (['course.v2.error', 'course.v2.interrupted'].includes(ev.type)) stops++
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
  const toggle = page.getByTestId('auto-speak')
  if ((await toggle.getAttribute('aria-pressed')) === 'true') await toggle.click()
  await page.getByLabel('Личное сообщение').fill(probe.question)
  stage = 'answer'
  const posted = page.waitForResponse((r) => r.url().endsWith('/messages'))
  await click('Отправить')
  const response = await posted
  if (!response.ok()) stage += '-' + response.status()
  assert(response.ok())
  const { messageId } = await response.json()
  const reply = page.locator('#reply-' + messageId)
  await reply.waitFor()
  await page.getByText(/viola/i).first().waitFor()
  // Reproduce a second client changing the lesson without sending a
  // local stop command. Use the same session and normal mutation guards.
  const base = response.url().replace(/\/lesson\/messages$/, '')
  const read = async (url: string) => {
    const res = await page.request.get(url, { maxRedirects: 0 })
    assert(res.ok())
    return res.json()
  }
  const write = async (url: string, version: number, data: object) => {
    const res = await page.request.post(url, {
      data,
      maxRedirects: 0,
      headers: {
        Origin: e.COURSES_ORIGIN!,
        'X-CSRF-Token': response.request().headers()['x-csrf-token'],
        'If-Match': JSON.stringify(String(version)),
        'Idempotency-Key': randomUUID(),
      },
    })
    if (!res.ok()) stage += '-' + res.status()
    assert(res.ok())
    return res.json()
  }
  const lesson = switchScope ? await read(base + '/lesson') : undefined
  const enrollment = switchScope ? await read(base) : undefined
  stage = 'speak'
  if (mode === 'before') {
    memory('revoke')
    revoked = true
  }
  await click('Озвучить')
  const until = async (ok: () => boolean) => {
    const start = Date.now()
    while (!ok()) {
      assert(Date.now() - start < 16000 && !failed)
      await page.waitForTimeout(5)
    }
  }
  await until(() => !!bind?.())
  const slot = bind!()!.slot
  const sends = () => Number(query.get(slot)!.n)
  stage = 'trigger'
  if (switchScope || ['waiting', 'rollback', 'drop', 'repeat'].includes(mode)) {
    await until(() => sends() === 1)
    assert.equal(audio, 0)
    if (switchScope) {
      stage = 'change-' + mode
      assert(lesson.agentId === 'tutor' && lesson.scope === 'personal')
      if (mode === 'generation') {
        const requested = await write(base + '/transfers', enrollment.version, { target: 'reference' })
        const url = e.COURSES_ORIGIN + '/v1/courses/transfers/' + requested.transferId
        stage = 'verify-transfer'
        let transfer = await read(url)
        for (let i = 0; i < 100 && transfer.state !== 'verified'; i++) {
          await page.waitForTimeout(200)
          transfer = await read(url)
        }
        assert.equal(transfer.state, 'verified')
        stage = 'commit-transfer'
        const committed = await write(url + '/actions', transfer.version, { action: 'commit' })
        assert.equal(committed.state, 'committed')
      } else {
        const change =
          mode === 'agent' ? { agentId: 'mentor' } : { scope: 'role', conversation: true, scene: 'new' }
        await write(base + '/lesson/settings', enrollment.version, { scopeRev: lesson.scopeRev, ...change })
      }
      stage = 'readback'
      const next = await read(base + '/lesson')
      if (mode === 'generation') assert(next.generation > lesson.generation)
      else {
        assert(next.scopeRev !== lesson.scopeRev && next.generation === lesson.generation)
        if (mode === 'scene')
          assert(
            next.scope === 'role' &&
              next.sceneId &&
              !lesson.scenes.some((s: { sceneId: string }) => s.sceneId === next.sceneId),
          )
      }
      assert.equal(next.agentId, mode === 'agent' ? 'mentor' : 'tutor')
      switched = true
    } else if (mode === 'waiting') {
      memory('revoke')
      revoked = true
    } else if (mode === 'drop') {
      assert(drop)
      await drop()
    } else if (mode === 'repeat') {
      await click('Остановить')
    } else await selectVoice(directory, call, randomUUID(), 1, 'L')
  }
  stage = 'interrupt'
  if (mode !== 'drop') await until(() => stops > 0)
  else await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor({ state: 'hidden' })
  await page.waitForTimeout(900)
  if (switchScope) {
    assert.equal(interrupts, 1)
    assert.equal(authorityErrors, 1)
    assert.equal(stops, 2)
  }
  assert.equal(end, 0)
  assert.equal(late, 0)
  assert.equal(speaks, 1)
  assert.equal(mode === 'first', audio > 0)
  if (['drop', 'repeat'].includes(mode)) assert(await reply.isVisible())
  if (mode === 'rollback' || mode === 'repeat') {
    stage = mode === 'rollback' ? 'local' : 'replay'
    if (mode === 'rollback')
      await selectVoice(directory, call, randomUUID(), 1, 'L').then(
        () => assert.fail(),
        () => {},
      )
    await click('Озвучить')
    await until(() => end === 1)
    await page.waitForTimeout(1200)
    assert(audio > 0 && Number(speaks) === 2 && stops === 1)
  } else if (mode !== 'drop') assert(revoked || switched)
  assert.equal(sends(), mode === 'before' ? 0 : mode === 'repeat' ? 2 : 1)
  assert.equal(bind!()?.slot, slot)
  stage = 'ok'
} catch (error) {
  if (error instanceof Error) console.error(error.name, (error as NodeJS.ErrnoException).code)
  process.exitCode = 1
} finally {
  console.log(
    JSON.stringify({
      mode,
      stage,
      audio,
      end,
      late,
      stops,
      interrupts,
      authorityErrors,
      speaks,
      revoked,
      switched,
    }),
  )
  await browser.close()
  db.close()
}
