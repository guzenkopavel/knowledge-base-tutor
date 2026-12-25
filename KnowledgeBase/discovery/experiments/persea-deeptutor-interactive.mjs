// Only these hand-written test fixtures run in Chrome. This is not a widget host.
// From repository root: node KnowledgeBase/discovery/experiments/persea-deeptutor-interactive.mjs
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

function widget(label, values, resetWorks = true) {
  return `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Проверка</title></head><body>
<label>${label} <input type="range" min="0" max="${values.length - 1}" value="0"></label>
<output></output><button type="button" id="reset">Сначала</button>
<script>
const values = ${JSON.stringify(values)};
const range = document.querySelector('input');
function show() { document.querySelector('output').textContent = values[range.value]; }
range.addEventListener('input', show);
document.querySelector('button').onclick = () => { ${resetWorks ? "range.value = '0'; show();" : ''} };
show();
</script></body></html>`
}

// Test the observable values, independently of how a real renderer animates them.
const stages = ['09:00 Анна', '09:05 Выход', '09:10 Борис', '09:20 Сеть', '10:00 Анна']
const ruler = ['0 с, 1 м', '1 с, 5 м', '2 с, 5 м', '3 с, 5 м', '4 с, 5 м', '5 с, 3.5 м', '6 с, 2 м']
const plot = ['0 с, x=2, s=0', '1 с, x=4, s=2', '2 с, x=6, s=4', '3 с, x=6, s=4',
  '4 с, x=3.5, s=6.5', '5 с, x=1, s=9', '6 с, x=-1.5, s=11.5', '7 с, x=-4, s=14']
const cases = {
  static: '<html><body><p>Материал для чтения</p></body></html>',
  A17: widget('Событие', stages),
  A17_missing: widget('Событие', stages.slice(0, -1)),
  G6: widget('Время', ruler),
  G6_reset: widget('Время', ruler, false),
  G9: widget('Время', plot),
  G9_path: widget('Время', plot.with(5, '5 с, x=1, s=1')),
}

const root = process.env.COURSES_DEEPTUTOR_ROOT || join(homedir(), '.local/share/persea-deeptutor')
const probe = fileURLToPath(new URL('./persea-deeptutor-interactive.py', import.meta.url))
const checked = spawnSync(join(root, 'venv/bin/python'), ['-B', probe], {
  input: JSON.stringify(cases), encoding: 'utf8', timeout: 30000,
  env: { PATH: process.env.PATH, PYTHONPATH: join(root, 'src') },
})
if (checked.error) throw checked.error
assert.equal(checked.status, 0, checked.stderr)
process.stdout.write(checked.stdout)

// Build a separate reference from SRC-30, never from the page's script.
const fixture = JSON.parse(readFileSync(new URL(
  '../../SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json', import.meta.url,
), 'utf8'))
assert.equal(fixture.format, 'persea.lesson-tools.example/1')
const names = { create: 'Анна', exit: 'Выход', other: 'Борис', online: 'Сеть', return: 'Анна' }
function reference(source) {
  if (source === 'A-17@1') {
    return fixture.sources[source].events.map(({ id, time }) => ({
      id, label: `${time} ${names[id]}`,
    }))
  }
  const { t, x } = fixture.examples.find(ex => ex.generatedExample?.id === source).generatedExample
  const result = []
  let distance = 0
  for (let second = 0; second <= t.at(-1); second++) {
    const i = t.findIndex(end => end >= second && end > 0)
    const speed = (x[i] - x[i - 1]) / (t[i] - t[i - 1])
    const position = x[i - 1] + speed * (second - t[i - 1])
    if (second > 0) distance += Math.abs(speed)
    const value = source === 'G6@1' ? `${position} м` : `x=${position}, s=${distance}`
    result.push({ id: second, label: `${second} с, ${value}` })
  }
  return result
}

// Actual browser observations stay with the verifier, outside the reusable data.
const traces = new Map()
const accepted = []
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true })
try {
  console.log('Chrome', browser.version())
  for (const [name, html] of Object.entries(cases)) {
    if (name === 'static') continue
    const context = await browser.newContext({ offline: true, serviceWorkers: 'block' })
    try {
      const requests = []
      const host = 'https://lesson.example.invalid/'
      const srcdoc = html.replaceAll('&', '&amp;').replaceAll('"', '&quot;')
      await context.route('**/*', route => {
        if (route.request().url() === host) {
          const body = `<!doctype html><meta charset="utf-8"><iframe sandbox="allow-scripts" title="Проба" srcdoc="${srcdoc}"></iframe>`
          return route.fulfill({ status: 200, contentType: 'text/html', body })
        }
        requests.push(route.request().url())
        return route.abort()
      })
      const page = await context.newPage()
      page.setDefaultTimeout(4000)
      const errors = []
      page.on('pageerror', e => errors.push(e.message))
      await page.goto(host)
      const frame = page.frameLocator('iframe')
      const isCase = name.startsWith('A17')
      const input = frame.getByRole('slider', { name: isCase ? 'Событие' : 'Время' })
      const output = frame.locator('output')
      await input.waitFor({ state: 'visible' })
      assert(await output.isVisible())
      const source = isCase ? 'A-17@1' : `${name.split('_')[0]}@1`
      const states = reference(source)
      const reset = frame.getByRole('button', { name: 'Сначала' })
      const trace = []
      async function observe(action) {
        const label = await output.innerText()
        const index = await input.inputValue()
        trace.push({ action, label, index })
        return { label, index }
      }
      let matches = (await input.getAttribute('max')) === String(states.length - 1)
      let resets = true
      async function check(action, i) {
        const { label, index } = await observe(action)
        if (label !== states[i].label || index !== String(i)) matches = false
        return label
      }
      const observed = [await check('start', 0)]
      for (let i = 1; i < states.length; i++) {
        await input.press('ArrowRight')
        observed.push(await check('next', i))
      }
      for (let i = states.length - 2; i >= 0; i--) {
        await input.press('ArrowLeft')
        await check('previous', i)
      }
      for (let i = 0; i < states.length; i++) {
        await input.press('Home')
        await check('home', 0)
        for (let j = 1; j <= i; j++) {
          await input.press('ArrowRight')
          await check('next', j)
        }
        await reset.press('Enter')
        const { label, index } = await observe('reset')
        if (label !== states[0].label || index !== '0') resets = false
      }
      assert.deepEqual([errors, requests], [[], []])
      assert.equal(matches, !['A17_missing', 'G9_path'].includes(name))
      assert.equal(resets, name !== 'G6_reset')
      const key = isCase ? 4 : source === 'G6@1' ? 3 : 5
      console.log(`${name} | ${observed[key]} | reset=${resets} | behavior=${matches && resets}`)
      // Export only IDs of allowed states. No page text, markup or handler is copied.
      if (matches && resets) {
        accepted.push({ source, ids: states.map(row => row.id) })
        traces.set(source, trace)
      }
    } finally {
      await context.close()
    }
  }
} finally {
  await browser.close()
}

// Reproduce the observed interaction with only allowed indices and the source, without Chrome.
const replay = JSON.parse(JSON.stringify(accepted))
assert.deepEqual(replay.map(x => x.source), ['A-17@1', 'G6@1', 'G9@1'])
for (const { source, ids } of replay) {
  const states = reference(source)
  assert.deepEqual(ids, states.map(row => row.id))
  const values = new Map(states.map(row => [row.id, row.label]))
  let index = 0
  const trace = traces.get(source)
  for (const step of trace) {
    switch (step.action) {
      case 'start':
      case 'home':
      case 'reset':
        index = 0
        break
      case 'next':
        index = Math.min(index + 1, ids.length - 1)
        break
      case 'previous':
        index = Math.max(0, index - 1)
        break
      default:
        assert.fail('Unexpected action')
    }
    assert.equal(String(index), step.index)
    assert.equal(values.get(ids[index]), step.label)
  }
  console.log(`replay | ${source} | ${ids.length} states | ${trace.length} observations | OK`)
}
