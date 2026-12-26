// Read-only checks of the manual learning entry points. No intent, enrollment,
// lesson, or submission is created. Login creates a local session only.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert.equal(new URL(origin).hostname, '127.0.0.1')
const profiles = [
  { name: 'Ручной урок Ф6', title: 'Вводная физика для 6-го класса' },
  { name: 'Ручной перенос Ф6', title: 'Физика · самостоятельная проба F1', transfer: true },
  { name: 'Ручной урок Ф9', title: 'Физика для 9-го класса. Демонстрационный модуль', kind: 'import' },
  { name: 'Ручной урок А-17', title: 'Mobile AppSec. Общий планшет', kind: 'request' },
]
const browser = await chromium.launch({ channel: 'chrome' })
try {
  for (const profile of profiles) {
    const context = await browser.newContext()
    try {
      const page = await context.newPage()
      page.setDefaultTimeout(15000)
      const errors = []
      const writes = []
      page.on('response', response => {
        const path = new URL(response.url()).pathname
        // Learning checks the anonymous capabilities endpoint at startup.
        if (response.status() >= 400 && !(response.status() === 401 && path === '/v2/courses/capabilities')) {
          errors.push(response.status() + ' ' + path)
        }
      })
      page.on('request', request => {
        const path = new URL(request.url()).pathname
        if (request.method() !== 'GET' && path.startsWith('/v2/courses/')) writes.push(path)
      })
      await page.goto(origin + '/?learning=1')
      await page.getByText('Проверка замысла', { exact: true }).click()
      await page.getByRole('button', { name: profile.name, exact: true }).click()
      await page.getByRole('heading', { name: 'Доступные программы' }).waitFor()
      const card = page.locator('.lc-grid article').filter({ has: page.getByRole('heading', { name: profile.title, exact: true }) })
      await card.getByRole('button', { name: 'Начать курс' }).waitFor()
      if (profile.transfer) {
        for (const family of ['F2', 'F4']) {
          await page.getByRole('heading', { name: 'Физика для 9-го класса · продолжение ' + family }).waitFor()
        }
      }
      if (profile.kind) {
        await card.getByRole('button', { name: 'Подобрать программу' }).click()
        await page.getByRole('button', { name: 'Начать обсуждение' }).waitFor()
        await page.getByLabel('Основа программы').selectOption(profile.kind)
        if (profile.kind === 'import') {
          await page.getByLabel('Добавить разрешённую итоговую проверку').waitFor()
        } else {
          assert.match(await page.getByLabel(/^Цель/).inputValue(), /планшета/)
        }
        await page.getByRole('button', { name: 'Закрыть' }).click()
      }
      await page.reload()
      await page.getByRole('heading', { name: 'Доступные программы' }).waitFor()
      assert.deepEqual(writes, [], profile.name + ' не должна создавать учебные записи')
      assert.deepEqual(errors, [], profile.name + ' не должна получать ошибки API')
      console.log(profile.name + ' — вход, каталог и восстановление проверены без учебных записей')
    } finally {
      await context.close()
    }
  }
} finally {
  await browser.close()
}
