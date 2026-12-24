/** L05 synthetic speech in the isolated candidate. No raw utterance in logs. */
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { learner } from './live-fixtures'
import { reference } from './live-timing'
import type { DTO } from '@persea/courses-contracts'
const url = process.env.COURSES_ORIGIN
assert(url === 'http://127.0.0.1:18850' && process.env.COURSES_MV_TEST === '1')
assert(new URL(process.env.COURSES_DSN!).port === '18849')
const directory = mkdtempSync(join(tmpdir(), 'persea-pauses-'))
function fragment(text: string) {
  const path = join(directory, 'part.aiff')
  execFileSync('say', ['-v', 'Samantha', '-r', '145', '-o', path, text])
  const bytes = execFileSync('ffmpeg', [
    '-loglevel',
    'error',
    '-i',
    path,
    '-f',
    's16le',
    '-ar',
    '48000',
    '-ac',
    '1',
    'pipe:1',
  ])
  const { start, end } = reference(new Int16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2))
  return bytes.subarray(Math.round(start * 48) * 2, (Math.round(end * 48) + 1) * 2)
}
async function run(ms: number) {
  const raw = ms
    ? Buffer.concat([
        fragment('Can I have one'),
        Buffer.alloc(ms * 96),
        fragment('Sorry, two towels, please?'),
      ])
    : fragment('Can I have one towel, please?')
  const path = join(directory, ms + '.wav')
  execFileSync(
    'ffmpeg',
    [
      '-loglevel',
      'error',
      '-f',
      's16le',
      '-ar',
      '48000',
      '-ac',
      '1',
      '-i',
      'pipe:0',
      '-af',
      'adelay=1100:all=1,apad=pad_dur=90',
      path,
    ],
    { input: raw },
  )
  const browser = await chromium.launch({
    channel: 'chrome',
    args: [
      '--use-fake-device-for-media-stream',
      '--use-fake-ui-for-media-stream',
      '--use-file-for-fake-audio-capture=' + path,
    ],
  })
  try {
    const page = await browser.newPage({ permissions: ['microphone'] })
    page.setDefaultTimeout(45000)
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    let latest: DTO['Progress'] | undefined
    let speech = 0,
      starts = 0,
      finals = 0,
      accepted = 0,
      competing = false,
      clear = false
    page.on('response', async (r) => {
      if (r.ok() && r.url().endsWith('/progress')) latest = await r.json()
    })
    page.on('websocket', (ws) =>
      ws.on('framereceived', ({ payload }) => {
        if (typeof payload !== 'string') return
        const e = JSON.parse(payload)
        if (e.type === 'course.v2.speaking') speech++
        if (e.type === 'course.v2.start') starts++
        if (e.type !== 'course.v2.final') return
        finals++
        if (e.decision.operationId) accepted++
        competing = /\b(one|1)\b.*\b(two|2)\b/i.test(e.text)
        clear = /\b(one|1) towel/i.test(e.text)
      }),
    )
    await page.goto(url!)
    await page.getByLabel('Ключ доступа').fill(learner())
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    await click('Начать')
    await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
    await click('Отправить')
    await click('Дальше')
    await page.locator('textarea:enabled').waitFor()
    await page.getByTestId('auto-speak').click()
    await page.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
    await click('Автоматически')
    await page.getByRole('button', { name: 'Автоматически', pressed: true }).waitFor()
    await click('Говорить')
    await page.getByText('Микрофон включён', { exact: true }).waitFor()
    await page.getByText('Микрофон выключен').waitFor()
    await page.waitForTimeout(300)
    console.log(JSON.stringify({ ms, starts, finals, accepted, competing, clear }))
    assert.equal(starts, 1)
    assert.equal(finals, 1)
    if (ms) {
      assert.equal(speech, 0, 'no speech during an unconfirmed correction')
      assert(competing && accepted === 0, 'expected a single unresolved correction')
      await page.getByLabel('Ваш ответ').fill('Can I have two towels, please?')
      await click('Отправить')
    } else assert(clear && accepted === 1, 'clear wrong number was not automatically accepted')
    await page.getByRole('heading', { name: ms ? 'Курс завершён' : 'Результат попытки' }).waitFor()
    await page.waitForLoadState('networkidle')
    assert.equal(latest?.attempts.length, 2)
    assert.equal(latest?.attempts[1].result?.criteria.quantity, ms ? 'met' : 'retry')
    await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor()
    await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor({ state: 'hidden' })
    assert.equal(speech, 1)
    console.log(JSON.stringify({ ms, speech, result: ms ? 'corrected' : 'wrong quantity' }))
  } finally {
    await browser.close()
  }
}
try {
  let failed = 0
  for (const ms of [300, 800, 1500, 0])
    try {
      await run(ms)
    } catch (e) {
      console.error(JSON.stringify({ ms, error: e instanceof Error ? e.name : 'failed' }))
      failed++
    }
  assert.equal(failed, 0)
} finally {
  rmSync(directory, { recursive: true, force: true })
}
