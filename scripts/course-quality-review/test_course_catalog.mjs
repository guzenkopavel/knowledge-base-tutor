import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import test from 'node:test'
import { chromium } from 'playwright'
import { loginRegistered, selectRegisteredCourse, checkEnrollment } from '../../apps/courses-web/tests/course-fixture-proof.ts'

const eid = '00000000-0000-4000-8000-000000000001'
const course = { course: 'english-foundations', edition: '1', editionId: 'ed1', title: 'A1' }
const deferred = () => {
  let resolve
  const promise = new Promise(r => { resolve = r })
  return { promise, resolve }
}
const html = `<!doctype html><meta charset="utf-8">
<label>Ключ доступа<input></label><button id="login">Войти</button><main></main>
<script>
document.querySelector('#login').onclick = async () => {
  const r = await fetch('/v1/courses/session', {method:'POST'});
  if (!r.ok) return;
  const c = await (await fetch('/v1/courses/catalog?ui=1')).json();
  for (let i=0; i<(c.duplicateCard ? 2 : 1); i++) {
    const card=document.createElement('button'); card.className='course';
    const h=document.createElement('h2'); h.textContent='A1'; card.append(h);
    const s=document.createElement('small'); s.textContent='Редакция 1'; card.append(s);
    card.onclick=()=>fetch('/v1/courses/enrollments',{method:'POST'});
    document.querySelector('main').append(card);
  }
};
</script>`

test('local browser waits for login and rendered card, rejects unsafe catalog and enrollment', { timeout: 60000 }, async () => {
  let state
  const server = createServer(async (req, res) => {
    const url = new URL(req.url, 'http://localhost')
    const json = (status, data) => {
      res.writeHead(status, { 'content-type': 'application/json' })
      res.end(JSON.stringify(data))
    }
    if (url.pathname === '/') {
      res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
      return res.end(html)
    }
    if (url.pathname === '/v1/courses/session') {
      state.loginSeen.resolve()
      await state.loginGate.promise
      return json(state.loginStatus ?? 200, {})
    }
    if (url.pathname === '/v1/courses/catalog') {
      state.catalogReads++
      if (url.search) {
        state.uiSeen.resolve()
        await state.uiGate.promise
        return json(200, { duplicateCard: state.duplicateCard })
      }
      return json(state.catalogStatus ?? 200, { courses: state.courses ?? [course] })
    }
    if (url.pathname === '/v1/courses/enrollments' && req.method === 'POST') {
      state.enrolls++
      return json(state.enrollStatus ?? 200, { enrollmentId: eid })
    }
    if (url.pathname === '/v1/courses/enrollments/' + eid)
      return json(200, { enrollmentId: eid, ...course, lesson: 'cafe', current: { activity: 'cafe.order' }, ...state.view })
    return json(404, {})
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const browser = await chromium.launch({
    ...(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {}),
    args: ['--mute-audio', '--disable-background-networking'],
  })
  const origin = 'http://127.0.0.1:' + server.address().port
  try {
    for (const arm of ['A', 'D']) {
      for (const scenario of ['delayed', 'login403', 'catalog403', 'wrongEdition', 'duplicateCatalog',
        'duplicateCard', 'missingRights', 'existing', 'enroll403', 'wrongActivity']) {
        state = { loginSeen: deferred(), loginGate: deferred(), uiSeen: deferred(), uiGate: deferred(),
          catalogReads: 0, enrolls: 0 }
        if (scenario === 'login403') state.loginStatus = 403
        if (scenario === 'catalog403') state.catalogStatus = 403
        if (scenario === 'wrongEdition') state.courses = [{ ...course, edition: '2' }]
        if (scenario === 'duplicateCatalog') state.courses = [course, course]
        if (scenario === 'duplicateCard') state.duplicateCard = true
        if (scenario === 'missingRights') state.courses = [{ ...course, requiredCapabilities: ['unknown'] }]
        if (scenario === 'existing') state.courses = [{ ...course, enrollmentId: eid }]
        if (scenario === 'enroll403') state.enrollStatus = 403
        if (scenario === 'wrongActivity') state.view = { current: { activity: 'cafe.other' } }
        const context = await browser.newContext({ serviceWorkers: 'block' })
        await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
        const page = await context.newPage()
        page.setDefaultTimeout(3000)
        try {
          await page.goto(origin)
          const login = loginRegistered(page, 'synthetic')
          await state.loginSeen.promise
          assert.equal(state.catalogReads, 0, arm + ' catalog before login')
          state.loginGate.resolve()
          if (scenario === 'login403') {
            await assert.rejects(login, /login unavailable/)
            assert.equal(state.enrolls, 0)
            continue
          }
          await login
          await state.uiSeen.promise
          let marked = false
          const selection = selectRegisteredCourse(page, () => { marked = true })
          // Attach rejection handling before releasing the browser's catalog response.
          const outcome = selection.then(value => ({ value }), error => ({ error }))
          assert.equal(await page.locator('.course').count(), 0)
          state.uiGate.resolve()
          const result = await outcome
          const rejected = ['catalog403', 'wrongEdition', 'duplicateCatalog', 'duplicateCard', 'missingRights', 'existing', 'enroll403'].includes(scenario)
          if (rejected) {
            assert(result.error, arm + ' ' + scenario)
            assert.equal(state.enrolls, scenario === 'enroll403' ? 1 : 0)
            assert.equal(marked, scenario === 'enroll403')
          } else {
            assert.deepEqual(result.value, { editionId: 'ed1', enrollment: eid })
            assert.equal(state.enrolls, 1)
            assert(marked)
            const check = checkEnrollment(page, eid, 'ed1', 'cafe')
            if (scenario === 'wrongActivity') await assert.rejects(check, /Unexpected course activity/)
            else await check
          }
        } finally {
          state.loginGate.resolve()
          state.uiGate.resolve()
          await context.close()
        }
      }
    }
  } finally {
    await browser.close()
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
})
