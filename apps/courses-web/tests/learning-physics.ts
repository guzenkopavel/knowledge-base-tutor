/** Local Chrome acceptance. Only the two dedicated synthetic learners are used.
 * Re-run on a fresh lab for a cold path; after interruption, reopen the same lesson.
 */
import { chromium, type Page, type Locator } from 'playwright'
import { strict as assert } from 'node:assert'
import type { LearningDTO as D } from '@persea/courses-contracts'
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
const qa = ['qa-new', 'qa-motion'] as const
const tasks: Record<string, string[]> = {
  'start-ruler': ['1–2 с', '3 м'],
  'F1-ruler': ['2–4 с', '10 м'],
  'F2-ruler': ['1–3 с', '7 м'],
  'F1-graph': ['2–4 с', '10 м', '+3; 0; −2 м/с', '+2 м', '1,67 м/с'],
  'F2-graph': ['1–3 с', '7 м', '−3; 0; +2 м/с', '+1 м', '1,40 м/с'],
  'F3-graph': ['1–3 с', '6 м', '+3; 0; −1,5 м/с', '0 м', '1,2 м/с'],
  'F4-graph': ['2–3 с', '11 м', '−2; 0; +3,5 м/с', '+3 м', '2,2 м/с'],
  'bridge-graph': ['2–4 с', '7 м', '+2; 0; −3 м/с', '+1 м', '1,4 м/с'],
  'return-graph': ['нет', '4 м', '+2; −2 м/с', '0 м', '2 м/с'],
}
const button = (p: Page | Locator, name: string) => p.getByRole('button', { name, exact: true })
const keys = ['stop', 'distance', 'velocity', 'displacement', 'mean-speed', 'justification']
const url = origin + '/?learning=1'
let stage = ''
async function run(who: (typeof qa)[number]) {
  const context = await browser.newContext({
    viewport: who === 'qa-new' ? { width: 412, height: 900 } : { width: 1280, height: 920 },
  })
  context.setDefaultTimeout(180000)
  const login = await context.request.post(origin + '/lab/login/' + who, {
    headers: { Origin: origin },
    timeout: 90000,
  })
  assert.equal(login.status(), 200)
  const page = await context.newPage()
  const errors: string[] = []
  page.on('requestfailed', (r) => {
    if (r.url().includes('/v2/')) console.error('failed', r.resourceType(), r.failure()?.errorText)
  })
  page.on('pageerror', (e) => errors.push(e.name))
  page.on('response', (r) => {
    if (r.status() >= 400 && r.url().includes('/v2/'))
      console.error('HTTP', r.status(), r.request().resourceType())
  })
  const ready = async () =>
    page.locator('main[aria-busy=false] > fieldset:not([disabled])').waitFor()
  const lesson = async (click: Locator, retries = 2): Promise<D['Lesson']> => {
    stage = await click.innerText()
    const at = Date.now()
    const [resp] = await Promise.all([
      Promise.race([
        page.waitForResponse((r) => r.url().endsWith('/lesson')),
        page
          .locator('.lc-alert')
          .waitFor()
          .then(async () => {
            throw Error(await page.locator('.lc-alert').innerText())
          }),
      ]),
      click.click(),
    ])
    if (resp.status() === 409 && retries > 0) {
      const stale = await resp.json()
      if (stale.code === 'version_conflict') {
        await ready()
        return lesson(button(page, 'Обновить'), retries - 1)
      }
    }
    assert.equal(resp.status(), 200)
    const raw = await resp.text()
    assert(!/"(evaluationRef|evaluation|answerKey|privateKey|solutionKey|modelPrompt)":/.test(raw))
    const l: D['Lesson'] = JSON.parse(raw)
    await ready()
    console.log(
      who,
      l.course,
      l.stepId,
      l.phase,
      Date.now() - at,
      l.variant,
      l.work?.revision ?? 0,
      l.feedback.map((f) => f.status).join(','),
    )
    return l
  }
  await page.goto(url)
  await page.evaluate((id) => {
    sessionStorage.labWho = id
  }, who)
  await page.reload()
  await page.getByText('Мои курсы', { exact: true }).waitFor()
  const home = async () => {
    await button(page, 'Курсы').click()
    await page.getByText('Мои курсы', { exact: true }).waitFor()
    await ready()
  }
  async function enter(intro: boolean) {
    const label = intro ? '6-го класса' : '9-го класса'
    const existing = page.locator('.lc-enroll').filter({ hasText: label })
    if (await existing.count()) return lesson(existing.first())
    const card = page.locator('.lc-grid article').filter({ hasText: label })
    if (who === 'qa-motion' && !intro) {
      await button(card, 'Подобрать программу').click()
      const dialog = page.getByRole('dialog')
      await dialog.getByLabel('Предыдущая программа').selectOption({ index: 1 })
      await button(dialog, 'Показать программу').click()
      await dialog.getByText('Что меняется', { exact: true }).waitFor()
      return lesson(button(dialog, 'Подтвердить переход'))
    }
    return lesson(button(card, 'Начать курс'))
  }
  async function cycle(intro: boolean) {
    let l = await enter(intro)
    for (let n = 0; n < 32 && l.phase !== 'complete'; n++) {
      if (l.phase === 'observe') {
        l = await lesson(button(page, 'Перейти к вопросу'))
        continue
      }
      if (l.phase === 'paused') {
        l = await lesson(button(page, 'Продолжить'))
        continue
      }
      if (l.phase === 'checking') {
        l = await lesson(button(page, 'Проверить готовность'))
        continue
      }
      const error =
        who === 'qa-new' && l.stepId === 'diagnostic'
          ? 'mean-speed'
          : intro && l.stepId === 'watch'
            ? 'distance'
            : ''
      if (l.phase === 'feedback') {
        for (const f of l.feedback)
          assert.equal(f.status, f.criterionId === error ? 'incorrect' : 'complete', f.criterionId)
        if (error === 'mean-speed')
          assert(l.feedback.find((f) => f.criterionId === error)?.reason.includes('интервал'))
        l = await lesson(button(page, 'Дальше'))
        continue
      }
      assert.equal(l.phase, 'answer')
      if (l.stepId === 'diagnostic' && !intro)
        assert.equal(l.variant, who === 'qa-new' ? 'F1-graph' : 'bridge-graph')
      if (l.stepId === 'transfer')
        assert.equal(l.variant, who === 'qa-new' ? 'F2-graph' : 'F4-graph')
      await page.locator('.lc-motion svg').waitFor()
      if (l.stepId === 'watch' && !l.work) {
        const animation = l.materials.find((m) => m.id === 'watch-V1')
        assert(animation)
        const b = page.getByRole('button').filter({ hasText: animation.title })
        l = await lesson(b)
        if (intro && !l.notes.length) {
          await page.getByLabel('Личная заметка').fill('Повторить движение назад')
          l = await lesson(button(page, 'Заметка'))
          assert(l.notes.some((n) => n.text === 'Повторить движение назад'))
        }
      }
      if (intro && l.stepId === 'example' && !l.work) {
        l = await lesson(page.getByRole('button').filter({ hasText: l.materials[0].title }))
        assert(Object.keys(l.assistance).length)
        const id = l.attemptId
        l = await lesson(button(page, 'Пауза'))
        const old = l.teacherId
        l = await lesson(page.getByRole('button', { name: /Сменить ·/ }).first())
        assert.notEqual(old, l.teacherId)
        await page.reload()
        await page.getByText('Мои курсы', { exact: true }).waitFor()
        l = await enter(true)
        l = await lesson(button(page, 'Продолжить'))
        assert.equal(id, l.attemptId)
        assert(Object.keys(l.assistance).length)
      }
      if (!l.work) {
        const values = [...tasks[l.variant]]
        values[5] = 'наклон = Δx/Δt'
        if (error === 'distance') values[1] = '2 м'
        if (error === 'mean-speed') values[4] = '2,5 м/с'
        for (const criterion of Object.keys(l.criteria)) {
          await page
            .locator('textarea[data-part="' + criterion + '"]')
            .fill(values[keys.indexOf(criterion)])
        }
        l = await lesson(button(page, 'Сохранить черновик'))
        assert.equal(l.work?.revision, 1)
      }
      l = await lesson(button(page, 'Сдать работу'))
    }
    assert.equal(l.phase, 'complete')
    await home()
  }
  if (who === 'qa-motion') await cycle(true)
  await cycle(false)
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/progress')),
    button(page, 'Прогресс').click(),
  ])
  const scores: D['Progress'] = await response.json()
  const graph = scores.courses.find((c) => c.title.includes('9-го класса'))!
  assert(graph.goals.every((g) => g.confirmed))
  if (who === 'qa-motion') {
    const distance = graph.goals.find((g) => g.requirementId === 'motion-path')!.criteria[0]
    assert(distance.history.some((p) => p.enrollmentId !== graph.enrollmentId && p.accepted))
    const read = graph.goals.find((g) => g.requirementId === 'motion-graph')!.criteria[0]
    assert(!read.history.some((p) => p.enrollmentId !== graph.enrollmentId))
  }
  assert.equal(scores.courses.length, who === 'qa-motion' ? 2 : 1)
  await page.getByText('Чему я научился', { exact: true }).waitFor()
  const [schedule] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/plan')),
    button(page, 'План').click(),
  ])
  const agenda: D['Schedule'] = await schedule.json()
  const actions = agenda.items.filter((item) => item.state === 'review')
  assert.equal(actions.length, 1)
  assert.equal(actions[0].enrollmentIds.length, who === 'qa-motion' ? 2 : 1)
  const [library] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/shelf')),
    button(page, 'Материалы').click(),
  ])
  const shelf = await library.json()
  assert.equal(JSON.stringify(shelf).includes('Повторить движение назад'), who === 'qa-motion')
  assert(shelf.items.some((item: { placement: string }) => item.placement === 'watch-V1'))
  const [copy] = await Promise.all([
    page.waitForResponse((r) => r.url().includes('/shelf/') && r.url().includes('watch-V1')),
    page
      .getByRole('button')
      .filter({
        hasText: shelf.items.find((item: { placement: string }) => item.placement === 'watch-V1')
          .title,
      })
      .first()
      .click(),
  ])
  assert.equal(copy.status(), 200)
  assert.deepEqual(errors, [])
  console.log(
    'verified',
    who,
    scores.independentWorks,
    graph.goals.map((g) => g.requirementId),
  )
  await context.close()
}
try {
  for (const who of qa)
    if (!process.env.PHYSICS_ACCOUNT || who === process.env.PHYSICS_ACCOUNT) await run(who)
} catch (error) {
  console.error('step', stage)
  throw error
} finally {
  await browser.close()
}
