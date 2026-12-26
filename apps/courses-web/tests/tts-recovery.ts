import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { build } from 'esbuild'

const bundle = await build({
  entryPoints: ['apps/courses-web/src/lesson-call.ts'],
  bundle: true,
  write: false,
  globalName: 'calls',
  plugins: [
    {
      name: 'no-microphone',
      setup(b) {
        b.onResolve({ filter: /capture-worklet/ }, () => ({ path: 'unused', namespace: 'unused' }))
        b.onLoad({ filter: /.*/, namespace: 'unused' }, () => ({ contents: "export default ''" }))
      },
    },
  ],
})
const browser = await chromium.launch({
  channel: 'chrome',
  args: ['--autoplay-policy=no-user-gesture-required'],
})
try {
  const page = await browser.newPage()
  await page.route('http://127.0.0.1:19998/', (r) =>
    r.fulfill({ contentType: 'text/html', body: '<main>Tea.</main>' }),
  )
  await page.goto('http://127.0.0.1:19998/')
  const ids: string[] = []
  await page.routeWebSocket('ws://127.0.0.1:19998/course.v2', (ws) => {
    ws.onMessage((raw) => {
      const event = JSON.parse(raw.toString())
      if (event.type === 'course.v2.open') ws.send(JSON.stringify({ type: 'course.v2.ready', callId: 'c' }))
      if (event.type !== 'course.v2.speak') return
      ids.push(event.requestId)
      ws.send(JSON.stringify({ type: 'course.v2.error', requestId: ids[0], code: 'tts' }))
      ws.send(JSON.stringify({ type: 'course.v2.interrupted', requestId: ids[0], playbackId: 'p' }))
      if (ids.length === 2) setTimeout(() => ws.close(), 100)
    })
  })
  await page.addScriptTag({ content: 'window.__name=(x)=>x;' + bundle.outputFiles[0].text })
  const result = await page.evaluate(async () => {
    const events: string[] = []
    const { LessonCall } = (window as any).calls
    const call = new LessonCall({
      input: () => events.push('input'),
      listening: () => {},
      playing: (on: boolean) => events.push(on ? 'playing' : 'stop'),
      speechFailed: () => events.push('tts'),
      failed: () => events.push('closed'),
    })
    await call.connect({ url: 'ws://127.0.0.1:19998/course.v2', callId: 'c', ticket: 'synthetic' })
    call.speak('d', 'auto', 'v')
    for (let i = 0; i < 100 && !events.includes('tts'); i++) await new Promise((r) => setTimeout(r, 10))
    call.speak('d', 'auto', 'v')
    for (let i = 0; i < 100 && !events.includes('closed'); i++) await new Promise((r) => setTimeout(r, 10))
    return events
  })
  // Test the shutdown deadline with an intentionally stalled output
  // cursor. This is a lifecycle test, never a C5 measurement.
  const shutdown = await page.evaluate(async () => {
    const { LessonCall } = (window as any).calls
    const snapshots: number[] = []
    for (const stalled of [false, true]) {
      const call = new LessonCall({})
      const output = call.context as AudioContext
      await output.resume()
      let cursor = 0
      let closes = 0
      const close = output.close.bind(output)
      output.getOutputTimestamp = () => ({ contextTime: cursor, performanceTime: performance.now() })
      output.close = () => {
        closes++
        return close()
      }
      call.stopPosition = 1
      call.close()
      call.close()
      snapshots.push(closes)
      if (!stalled) cursor = 1
      await new Promise((r) => setTimeout(r, 80))
      snapshots.push(closes)
      if (stalled) await new Promise((r) => setTimeout(r, 550))
      snapshots.push(closes)
    }
    return snapshots
  })
  assert.deepEqual(shutdown, [0, 1, 1, 0, 0, 1])
  assert.equal(new Set(ids).size, 2)
  assert.deepEqual(result, ['playing', 'stop', 'tts', 'playing', 'stop', 'closed'])
  console.log('PASS failed output, new request, late interrupted/error, disconnected transport')
} finally {
  await browser.close()
}
