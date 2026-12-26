// Open an existing private intent link from a signed-out browser. No writes
// except login/logout, and no model calls or enrollment.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const intent = process.env.LAB_INTENT_ID
const preview = process.env.LAB_PREVIEW_ID
assert(/^[0-9a-f-]{36}$/.test(intent || '') && /^personal-[0-9a-f-]{36}$/.test(preview || ''))
const course = process.env.LAB_COURSE_ID || 'mobile-appsec'
const profile = process.env.LAB_INTENT_PROFILE || 'Проверка голосового замысла'
const link = new URL('/?learning=1', origin)
for (const [key, value] of Object.entries({ course, intent, intentPreview: preview })) link.searchParams.set(key, value)
const browser = await chromium.launch({ channel: 'chrome' })
try {
  for (const correct of [true, false]) {
    const context = await browser.newContext()
    // Keep the UI assertions intact while allowing a slow local service.
    context.setDefaultTimeout(120000)
    const page = await context.newPage()
    const delay = Number(process.env.LAB_LINK_DELAY_MS || 0)
    assert(Number.isFinite(delay) && delay >= 0 && delay < 80000)
    let delayed = false
    if (correct && delay) await page.route('**/v2/courses/intents/' + intent, async route => {
      if (!delayed && route.request().method() === 'GET') {
        delayed = true
        await new Promise(resolve => setTimeout(resolve, delay))
      }
      await route.continue()
    })
    try {
      await page.goto(link.href)
      await page.getByRole('heading', { name: 'Учебная мастерская' }).waitFor()
      if (correct) {
        await page.getByText('Проверка замысла').click()
        await page.getByRole('button', { name: profile, exact: true }).click()
        try {
          await page.getByRole('region', { name: 'Предпросмотр программы' }).waitFor()
        } catch (error) {
          console.error('Предпросмотр не открылся', {
            parameters: [...new URL(page.url()).searchParams.keys()],
            alerts: await page.getByRole('alert').allTextContents(),
            status: await page.getByRole('status').allTextContents(),
          })
          throw error
        }
        const restored = new URL(page.url())
        assert.equal(restored.searchParams.get('intent'), intent)
        assert.equal(restored.searchParams.get('intentPreview'), preview)
        const response = await context.request.get(origin + '/v2/courses/intents/' + intent + '/previews/' + preview)
        assert.equal(response.status(), 200)
        const data = await response.json()
        assert(data.schedule, 'Для проверочного предпросмотра нужен расчёт времени')
        if (data.schedule) {
          const region = page.getByRole('region', { name: 'Предпросмотр программы' })
          const visible = await region.innerText()
          assert(visible.includes('Нагрузка всей программы · ' + data.schedule.requiredMinutes + ' мин'))
          assert(visible.includes('Доступно до срока · ' + data.schedule.availableMinutes + ' мин'))
          if (data.schedule.missingMinutes > 0) {
            assert(visible.includes('До срока не хватает ' + data.schedule.missingMinutes + ' мин'))
            await region.getByText('Начать сейчас с переносом остатка').waitFor()
            await region.getByRole('button', { name: 'Изменить окна занятий' }).waitFor()
            assert(await region.getByRole('button', { name: 'Согласиться и начать эту программу' }).isDisabled())
          }
        }
        await page.reload()
        await page.getByRole('region', { name: 'Предпросмотр программы' }).waitFor()
        assert.equal(new URL(page.url()).searchParams.get('intentPreview'), preview)
      } else {
        await page.getByRole('button', { name: 'Войти как Мира' }).click()
        await page.getByRole('alert').getByText(/Ссылка недоступна для выбранного профиля/).waitFor()
        const rejected = new URL(page.url())
        for (const key of ['course', 'intent', 'intentPreview']) assert.equal(rejected.searchParams.get(key), null)
        assert.equal(await page.getByRole('region', { name: 'Предпросмотр программы' }).count(), 0)
      }
    } finally { await context.close() }
  }
  console.log('Ссылка восстановлена после входа владельца. Чужой профиль не получил доступ к предпросмотру.')
} finally { await browser.close() }
