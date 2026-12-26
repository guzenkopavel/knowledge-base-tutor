// Render public projections produced by the real compiler. The host records
// gestures only, and never invokes a model or submits a learner's work.
import { execFileSync } from 'node:child_process'
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const assemblies = JSON.parse(execFileSync('.venv/bin/python', ['apps/courses-web/tests/assembly-fixtures.py'], {
  env: { ...process.env, PYTHONPATH: '.' }, encoding: 'utf8',
}))
const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
  await page.addInitScript(value => { window.fixtureAssemblies = value }, assemblies)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const open = name => page.goto('http://127.0.0.1:' + address.port + '/tests/assembly-fixture.html?name=' + encodeURIComponent(name))
  await open('appsec.compare@1/A-17@1')
  await page.getByRole('button', { name: /09:10/ }).click()
  assert.equal(await page.locator('section.lc-motion').count(), 2)
  assert.equal(await page.getByText('Борис открывает разрешённую офлайн-сессию').count(), 3)
  await page.getByRole('button', { name: /09:20/ }).click()
  assert.equal(await page.getByText('Сеть восстановлена, Борис работает').count(), 3)
  assert.equal(await page.getByTestId('events').innerText(), 'event,event')
  assert.equal(await page.getByTestId('work').innerText(), '{}')
  await page.getByLabel('Моя строка правила').fill('Мой вариант')
  await page.getByLabel('Моё обоснование').fill('Моё объяснение')
  assert(!(await page.getByTestId('events').innerText()).includes('submit'))
  await page.getByRole('button', { name: 'Сдать работу' }).click()
  assert((await page.getByTestId('events').innerText()).endsWith('submit'))
  await page.goto('http://127.0.0.1:' + address.port + '/tests/assembly-fixture.html?teacher=1&name=' + encodeURIComponent('appsec.compare@1/A-17@1'))
  assert(await page.getByRole('button', { name: /09:10/ }).isDisabled())
  await page.getByRole('button', { name: 'Взять управление' }).click()
  assert(await page.getByRole('button', { name: /09:10/ }).isEnabled())

  await open('physics.ruler@1/G6@1')
  await page.getByLabel('Скорость').selectOption('0.5')
  await page.getByRole('button', { name: 'Следующий кадр' }).click()
  await page.getByLabel('Первая граница, с').fill('1')
  await page.getByLabel('Вторая граница, с').fill('4')
  await page.getByRole('button', { name: 'Отметить интервал' }).click()
  assert.equal(await page.getByTestId('selection').innerText(), '{"start":1,"end":4}')
  assert.equal(await page.getByTestId('work').innerText(), '{}')
  await page.getByRole('button', { name: 'Добавить отмеченные границы' }).click()
  assert.match(await page.getByTestId('work').innerText(), /"span.bounds":{"start":1,"end":4}/)
  await page.getByLabel('Без автоматического движения').check()
  assert(await page.getByRole('button', { name: 'Воспроизвести' }).isDisabled())

  await open('physics.compare@1/G9@1')
  assert.equal(await page.getByRole('img', { name: /по времени/ }).count(), 2)
  await page.getByLabel('Время модели').fill('5')
  assert.equal(await page.getByTestId('events').innerText(), 'time')
  const graphs = await page.locator('svg[role="img"]').evaluateAll(nodes => nodes.map(svg => {
    const points = svg.querySelector('polyline').points
    const xy = Array.from({ length: points.numberOfItems }, (_, i) => {
      const p = points.getItem(i); return [p.x, p.y]
    })
    const ticks = [...svg.querySelectorAll('[data-time-tick]')].map(g => Number(g.dataset.timeTick))
    const values = [...svg.querySelectorAll('[data-value-tick]')].map(g => ({
      value: Number(g.dataset.valueTick), y: Number(g.querySelector('text').getAttribute('y')) - 4,
    }))
    const cursor = Number(svg.querySelector('[data-time-cursor]').getAttribute('d').match(/^M([\d.]+)/)[1])
    const i = xy.findIndex((p, j) => j > 0 && p[0] >= cursor)
    const a = xy[i - 1], b = xy[i], y = a[1] + (b[1] - a[1]) * (cursor - a[0]) / (b[0] - a[0])
    const low = values[0], high = values.at(-1)
    const value = low.value + (high.value - low.value) * (y - low.y) / (high.y - low.y)
    return { ticks, value, cursor, spans: xy.slice(1).map((p, j) => p[0] - xy[j][0]), text: svg.textContent }
  }))
  assert.deepEqual(graphs.map(g => Math.round(g.value * 1000) / 1000), [1, 9])
  assert(Math.abs(graphs[0].cursor - graphs[1].cursor) < 0.001)
  for (const g of graphs) {
    assert(g.ticks.includes(2) && g.ticks.includes(3))
    assert(Math.abs(g.spans[0] / g.spans[1] - 2) < 0.001)
    assert(Math.abs(g.spans[2] / g.spans[1] - 4) < 0.001)
    assert(!/наклон|скорость/i.test(g.text))
  }
  await open('physics.compare@1/F1@1')
  const f1ticks = await page.locator('[data-time-tick]').evaluateAll(nodes => nodes.map(n => Number(n.dataset.timeTick)))
  assert(f1ticks.includes(2) && f1ticks.includes(4))
  await open('manual/F1')
  assert.equal(await page.getByRole('button', { name: 'Воспроизвести' }).count(), 0)
  assert(await page.getByRole('button', { name: 'Следующий кадр' }).isEnabled())
  await page.getByLabel('Первая граница, с').fill('2')
  await page.getByLabel('Вторая граница, с').fill('3')
  await page.getByRole('button', { name: 'Отметить интервал' }).click()
  assert.equal(await page.getByTestId('selection').innerText(), '{"start":2,"end":3}')
  assert.deepEqual(errors, [])
  console.log('Публичные проекции А-17, G6 и G9 проверены в Chrome.')
} finally { await browser?.close(); await server.close() }
