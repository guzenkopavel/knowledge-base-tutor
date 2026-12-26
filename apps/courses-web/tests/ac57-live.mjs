// Real isolated Web/Library preview. Preparation does not run a model.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19670'
const preview = process.env.LAB_PREVIEW_ID
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
const page = await context.newPage()
try {
  const login = await context.request.post(origin + '/lab/login/pilot-appsec', { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  await page.goto(origin + '/?learning=1')
  await page.evaluate(() => sessionStorage.setItem('labWho', 'pilot-appsec'))
  if (preview) {
    await page.goto(origin + '/?learning=1&course=mobile-appsec&preview=' + encodeURIComponent(preview))
  } else {
    await page.reload()
    await page.locator('.lc-grid article').filter({ hasText: 'Mobile AppSec' })
      .getByRole('button', { name: 'Подобрать программу' }).click()
    await page.getByLabel('Основа программы').selectOption('template')
    await page.getByRole('button', { name: 'Показать программу' }).click()
  }
  const section = page.getByRole('region', { name: 'Готовность материалов' })
  await section.waitFor()
  const id = new URL(page.url()).searchParams.get('preview')
  assert(id)
  const r = await context.request.get(origin + '/v2/courses/previews/' + id)
  assert.equal(r.status(), 200)
  const report = await r.json()
  const blocks = report.readiness.blocks
  const required = blocks.filter(b => b.required)
  const audio = blocks.find(b => !b.required && b.id.startsWith('format-'))
  assert(required.length && audio, 'Expected required goals and optional audio')
  assert.equal(audio.status, 'incomplete')
  if (preview) {
    assert(required.every(b => b.status === 'ready'), 'Required blocks are not ready')
    assert(report.publishable, 'Optional audio must not block the program')
    await page.reload()
    await section.waitFor()
    assert.equal(new URL(page.url()).searchParams.get('preview'), id)
    assert(await page.getByRole('button', { name: 'Начать обучение' }).isEnabled())
  } else {
    assert(required.some(b => b.status === 'pending'))
    assert(!report.publishable)
  }
  const catalog = await (await context.request.get(origin + '/v2/courses/catalog')).json()
  assert(!catalog.enrollments.some(e => e.requiredCapabilities.includes('mastery.v1')))
  console.log('Публичный ID', id, 'Блоки', blocks.map(b => [b.id, b.status, b.required]),
    'Доступен выпуск', report.publishable, 'Зачислений нет')
} finally {
  await context.close()
  await browser.close()
}
