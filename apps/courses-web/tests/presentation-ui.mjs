// Browser rendering checks with real compiler projections and a controlled
// host. Live Courses/DeepTutor selection is checked separately.
import { execFileSync } from 'node:child_process'
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const projections = JSON.parse(execFileSync('.venv/bin/python', ['apps/courses-web/tests/assembly-fixtures.py'], {
  env: { ...process.env, PYTHONPATH: '.' }, encoding: 'utf8',
}))
const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage({ viewport: { width: 375, height: 667 }, reducedMotion: 'reduce' })
  await page.addInitScript(value => { window.presentationAssemblies = value }, projections)
  const open = name => page.goto('http://127.0.0.1:' + address.port +
    '/tests/presentation-fixture.html?name=' + encodeURIComponent(name))
  const events = () => page.evaluate(() => window.presentationEvents)
  const waitPart = async part => {
    try {
      await page.waitForFunction(p => window.presentationEvents.some(e => e.type === 'shown' && e.part === p), part, { timeout: 8000 })
    } catch (error) {
      console.log('events', await events())
      console.log('visibility', await page.locator('[data-visible-part="' + part + '"]').evaluate(async el => {
        const { partIsVisible } = await import('/src/useVisibleParts.ts')
        return partIsVisible(el)
      }).catch(() => null))
      console.log(await page.locator('[data-visible-part="' + part + '"]').evaluate(el => {
        const r = el.getBoundingClientRect()
        return { rect: [r.left, r.top, r.right, r.bottom], viewport: [innerWidth, innerHeight],
          hits: [[r.left + 3, r.top + 3], [r.right - 3, r.bottom - 3],
            [r.left + r.width / 2, r.top + r.height / 2]].map(([x,y]) => document.elementFromPoint(x,y)?.tagName) }
      }).catch(() => null))
      throw error
    }
  }
  await open('physics.compare@1/G9@1')
  await page.evaluate(() => { document.querySelector('#visibility-host').style.opacity = '0' })
  await page.getByRole('button', { name: 'Взять управление' }).click({ force: true })
  await page.waitForTimeout(250)
  assert(!(await events()).some(e => e.type === 'shown'), 'Transparent ancestor must not count')
  await page.evaluate(() => {
    document.querySelector('#visibility-host').style.opacity = '1'
    const overlay = document.createElement('div')
    overlay.id = 'cover'; overlay.style.cssText = 'position:fixed;inset:0;background:white;z-index:99999'
    document.body.append(overlay)
  })
  await page.waitForTimeout(250)
  assert(!(await events()).some(e => e.type === 'shown'), 'Covered parts must not count')
  await page.evaluate(() => document.querySelector('#cover').remove())
  await page.locator('[data-visible-part="position"]').scrollIntoViewIfNeeded()
  await waitPart('position')
  assert(!(await events()).some(e => e.type === 'shown' && e.part === 'distance'))
  await page.locator('[data-visible-part="distance"]').scrollIntoViewIfNeeded()
  await waitPart('distance')
  await page.getByLabel('Время модели', { exact: false }).focus()
  await page.keyboard.press('ArrowLeft')
  await page.waitForFunction(() => window.presentationEvents.some(e => e.type === 'control' && e.address?.time !== 5 && e.address?.time !== undefined))
  await page.evaluate(() => { window.failPresentationControl = true })
  await page.getByRole('button', { name: 'Следующий кадр' }).click()
  await page.getByText(/Управление изменилось/).waitFor()
  const range = page.locator('input[type="range"]')
  await range.fill('3')
  await range.dispatchEvent('keyup', { key: 'ArrowRight' })
  await page.waitForFunction(() => window.presentationEvents.some(e => e.type === 'control' && e.address?.time === 3))
  await page.getByRole('button', { name: 'Отметить текущий момент' }).click()
  await page.getByText('Ваша отметка · 3 с').waitFor()
  await page.evaluate(() => window.dispatchEvent(new Event('fixture-teacher-mark')))
  await page.getByText(/Отметка преподавателя · Проверить этот момент/).scrollIntoViewIfNeeded()
  await waitPart('mark:mark-3')
  await open('appsec.compare@1/A-17@1')
  await page.getByRole('button', { name: 'Взять управление' }).click()
  await page.getByRole('button', { name: 'Нейтральный макет' }).click()
  assert.equal(await page.locator('[data-visible-part="after"]').count(), 0)
  await page.getByLabel('Событие').selectOption('online')
  await page.waitForFunction(() => window.presentationEvents.some(e => e.type === 'control' && e.address?.event === 'online'))
  assert.equal(await page.locator('[data-visible-part="before"]').count(), 0,
    'An alternate event must not acknowledge the target event')
  await page.getByLabel('Событие').selectOption('other')
  await page.locator('[data-visible-part="before"]').scrollIntoViewIfNeeded()
  await waitPart('before')
  assert((await events()).some(e => e.type === 'shown' && e.part === 'before' && e.address?.event === 'other'))
  await open('neutral/A-17')
  await page.getByRole('button', { name: 'Взять управление' }).click()
  await page.getByRole('region', { name: 'Нейтральный макет' }).waitFor()
  const accessibility = await page.locator('body').ariaSnapshot()
  assert(!/миниатюр/i.test(accessibility), 'Neutral accessibility tree must not reveal the comparison')
  assert.equal(await page.getByRole('img', { name: /миниатюр/i }).count(), 0)
  await open('physics.ruler@1/G6@1')
  await page.getByRole('button', { name: 'Взять управление' }).click()
  await page.locator('[data-visible-part="ruler"]').scrollIntoViewIfNeeded()
  await waitPart('ruler')
  await page.evaluate(() => {
    const style = document.createElement('style')
    style.id = 'hide-selection'; style.textContent = '[data-selected-interval]{opacity:0}'
    document.head.append(style)
  })
  await page.getByRole('button', { name: 'Отметить текущий момент' }).click()
  const share = page.getByRole('button', { name: 'Поделиться выбранным и задать вопрос' })
  await share.waitFor()
  assert(await share.isDisabled(), 'A hidden selection cannot be shared')
  assert(!(await events()).some(e => e.type === 'shown' && e.part === 'selection:ruler'))
  await page.evaluate(() => document.querySelector('#hide-selection').remove())
  await page.locator('[data-visible-part="selection:ruler"]').scrollIntoViewIfNeeded()
  await waitPart('selection:ruler')
  await share.waitFor({ state: 'visible' })
  assert(await share.isEnabled(), 'A visible confirmed selection can be shared')
  await share.click()
  assert((await events()).some(e => e.type === 'help'))
  await page.goto('http://127.0.0.1:' + address.port + '/tests/presentation-fixture.html?name=' +
    encodeURIComponent('physics.ruler@1/F1@1') + '&interval=1')
  await page.getByRole('button', { name: 'Взять управление' }).click()
  await page.getByLabel('Начало, с').fill('1'); await page.getByLabel('Конец, с').fill('3')
  await page.getByRole('button', { name: 'Отметить интервал' }).click()
  await page.locator('[data-visible-part="ruler"]').scrollIntoViewIfNeeded()
  await waitPart('ruler')
  await page.locator('[data-visible-part="selection:ruler"]').scrollIntoViewIfNeeded()
  await waitPart('selection:ruler')
  assert((await events()).some(e => e.type === 'shown' && e.part === 'selection:ruler' && e.address?.interval?.[1] === 5),
    'The learner selection must be shown separately from the original presentation address')
  const capabilityChecks = await page.evaluate(async () => {
    const { lessonCapabilities } = await import('/src/lesson-capabilities.ts')
    const reduced = lessonCapabilities()
    const keyboard = window.KeyboardEvent, pointer = window.PointerEvent
    try {
      Object.defineProperty(window, 'KeyboardEvent', { configurable: true, value: undefined })
      Object.defineProperty(window, 'PointerEvent', { configurable: true, value: undefined })
      return { reduced, noInput: lessonCapabilities() }
    } finally {
      Object.defineProperty(window, 'KeyboardEvent', { configurable: true, value: keyboard })
      Object.defineProperty(window, 'PointerEvent', { configurable: true, value: pointer })
    }
  })
  assert(!capabilityChecks.reduced.includes('motion.time'))
  assert(capabilityChecks.reduced.includes('manual-frames'))
  for (const cap of ['manual-frames', 'input.interval', 'input.event', 'input.text'])
    assert(!capabilityChecks.noInput.includes(cap), cap + ' requires browser input')
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.goto('http://127.0.0.1:' + address.port +
    '/tests/presentation-fixture.html?name=' + encodeURIComponent('physics.compare@1/F1@1') + '&lag=1')
  await page.getByRole('button', { name: 'Взять управление' }).click()
  const clock = page.locator('input[type="range"]')
  await clock.fill('0')
  await clock.dispatchEvent('keyup', { key: 'ArrowRight' })
  await page.getByRole('button', { name: 'Проверить возможности устройства' }).click()
  await page.getByLabel('Скорость').selectOption('0.5')
  await page.getByRole('button', { name: 'Воспроизвести' }).click()
  await page.getByRole('button', { name: 'Пауза' }).waitFor()
  await page.waitForTimeout(1200)
  const visibleTime = Number(await clock.inputValue())
  assert(visibleTime >= 0.4 && visibleTime <= 1.5, 'A delayed snapshot must not skip visible frames')
  await page.getByRole('button', { name: 'Пауза' }).click()
  const pause = (await events()).find(e => e.command === 'pause')
  assert(pause && Math.abs(pause.time - visibleTime) < 0.4, 'Pause must preserve the visible frame')
  await page.waitForTimeout(1500)
  assert(Math.abs(Number(await clock.inputValue()) - pause.time) < 0.11, 'Freeze while pause is pending')
  assert.equal((await events()).filter(e => e.command === 'pause').length, 1)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('http://127.0.0.1:' + address.port +
    '/tests/presentation-fixture.html?name=' + encodeURIComponent('physics.compare@1/F1@1') + '&teacherplay=1')
  await page.waitForFunction(() => window.presentationEvents.some(e => e.command === 'pause'))
  const teacherPause = (await events()).find(e => e.command === 'pause')
  assert.equal(teacherPause.time, undefined, 'Teacher playback must pause without a learner frame')
  assert(!(await events()).some(e => e.command === 'take_control'))
  console.log('Chrome проверил части, перекрытия, ручное управление, конфликт и узкий экран.')
} finally { await browser?.close(); await server.close() }
