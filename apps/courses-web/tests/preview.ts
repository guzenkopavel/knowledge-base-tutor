/** Component rendering on T-001 fixtures only. Not an integration test. */
import { chromium } from 'playwright'
import { preview } from 'vite'
import assert from 'node:assert/strict'
import view from '../../../packages/courses-contracts/examples/enrollment.json'
import confirmed from '../../../packages/courses-contracts/examples/confirmed.json'

const server = await preview({ preview: { host: '127.0.0.1', port: 18570, strictPort: true } })
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL })
try {
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 } })
  page.setDefaultTimeout(5000)
  let logged = false
  let outcome = false
  let disabled = false
  const course = {
    course: view.course,
    title: 'Английский A1',
    edition: '1',
    editionId: 'ed-1',
    enrollmentId: 'e-1',
  }
  await page.route('**/v1/courses/**', async (r) => {
    const path = new URL(r.request().url()).pathname.split('/').pop()
    const json = (data: unknown, status = 200) => r.fulfill({ status, json: data })
    if (path === 'session') {
      if (r.request().method() === 'POST') logged = true
      return logged ? json({ csrf: 'csrf', sessionId: 'sample' }) : json({ code: 'session_expired' }, 401)
    }
    if (path === 'catalog') return json({ version: 1, courses: [course] })
    if (path === 'progress')
      return json({
        goals: [
          { id: 'polite-request', title: 'Вежливо попросить указанный предмет', state: 'retry' },
          { id: 'quantity', title: 'Явно указать требуемое количество', state: 'pending' },
        ],
        attempts: [],
      })
    if (path === 'e-1')
      return json(
        outcome
          ? {
              ...view,
              current: null,
              feedback: confirmed.result,
              next: confirmed.next,
              allowedActions: ['next'],
            }
          : { ...view, allowedActions: disabled ? ['future'] : view.allowedActions },
      )
    if (path === 'submissions') {
      outcome = true
      return r.abort()
    }
    if (r.request().url().includes('/by-key/')) return json(confirmed)
    return json({ code: 'unavailable' }, 404)
  })
  const snap = async (name: string) => {
    if (process.env.COURSES_PREVIEW_DIR)
      await page.screenshot({ path: process.env.COURSES_PREVIEW_DIR + '/' + name + '.png', fullPage: true })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  }
  await page.goto('http://127.0.0.1:18570')
  await page.getByLabel('Ключ доступа').fill('fixture')
  await page.getByText('Войти').click()
  await page.getByText('Английский A1').waitFor()
  await snap('catalog')
  await page.getByText('Английский A1').click()
  await page.getByText(view.current.hint).waitFor()
  await snap('lesson')
  await page.setViewportSize({ width: 360, height: 740 })
  await snap('mobile')
  disabled = true
  await page.reload()
  await page.getByLabel('Ваш ответ').waitFor()
  assert(await page.getByLabel('Ваш ответ').isDisabled())
  disabled = false
  await page.reload()
  await page.getByLabel('Ваш ответ').fill(view.current.hint)
  await page.getByText('Отправить').click()
  await page.getByText('Сверяем ответ…').waitFor()
  await page.getByText(confirmed.result.reason).waitFor()
  await snap('feedback')
  await page.evaluate(() => localStorage.setItem('persea-course', 'next'))
  logged = false
  await page.reload()
  await page.getByLabel('Ключ доступа').waitFor()
  assert(!(await page.getByText(confirmed.result.reason).count()))
  console.log('T-001 preview fixtures passed')
} finally {
  await browser.close()
  await server.close()
}
