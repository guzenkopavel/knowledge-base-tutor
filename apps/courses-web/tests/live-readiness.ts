import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const observer = fileURLToPath(new URL('./live-observe.js', import.meta.url))

test('browser records actual input readiness and proves continuation socket', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    for (const reconnect of [false, true]) {
      const page = await browser.newPage()
      await page.setContent(`<button id="tab">Лично</button><button id="audio">Audio</button>
        <label>Личное сообщение<textarea disabled></textarea></label>
        <script>
          document.querySelector('#tab').onclick = () => setTimeout(() => {
            document.querySelector('textarea').disabled = false
          }, 60)
          window.WebSocket = class extends EventTarget {
            static OPEN = 1
            readyState = 1
            send() {}
          }
        </script>`)
      await page.addScriptTag({ path: observer })
      // The TSX test transform may annotate functions serialized to the page.
      await page.addScriptTag({ content: 'window.__name = (fn) => fn' })
      await page.evaluate(async () => {
        window.expectCourseInput('personal')
        const ticket = new Response(JSON.stringify({ callId: 'call' }))
        Object.defineProperty(ticket, 'url', { value: 'http://127.0.0.1/live-call-preparations' })
        await ticket.json()
        ;(window as any).socket = new WebSocket('ws://127.0.0.1/')
        ;(window as any).socket.dispatchEvent(new MessageEvent('message', {
          data: JSON.stringify({ type: 'course.v2.ready', callId: 'call' }),
        }))
      })
      assert.equal(await page.evaluate(() => window.liveTrace.marks.openChat), undefined)
      await page.getByRole('button', { name: 'Лично' }).click()
      await page.waitForFunction(() => window.liveTrace.marks.inputReady !== undefined)
      await page.getByRole('button', { name: 'Audio' }).click()
      const result = await page.evaluate(async (reconnect) => {
        const w = window as any
        const m = w.liveTrace.marks
        const reply = async (id: string, text: string) => {
          const response = new Response(JSON.stringify({ messageId: id, text, memoryState: 'ready' }))
          Object.defineProperty(response, 'url', { value: 'http://127.0.0.1/messages' })
          await response.json()
        }
        const audio = (socket: WebSocket, id: string) => socket.dispatchEvent(new MessageEvent('message', {
          data: JSON.stringify({ type: 'course.v2.audio', playbackId: id, deliveryId: id,
            segment: 0, pcm: 'AAA=' }),
        }))
        w.armTrace('preceding', '^hello$')
        await reply('first', 'hello')
        audio(w.socket, 'first')
        w.liveTrace.complete = true
        m.end = performance.now()
        w.armTrace('personal', '^viola$')
        await reply('second', 'viola')
        let socket = w.socket
        if (reconnect) {
          socket = new WebSocket('ws://127.0.0.1/')
          socket.dispatchEvent(new MessageEvent('message', { data: JSON.stringify({ type: 'course.v2.ready' }) }))
        }
        audio(socket, 'second')
        return { marks: m, same: w.liveTrace.sameSocket, mismatch: w.liveTrace.mismatch }
      }, reconnect)
      assert(result.marks.openChat <= result.marks.inputReady)
      assert(result.marks.previousReady <= result.marks.previousEnd)
      if (!reconnect) {
        assert(result.marks.ticket <= result.marks.channelReady)
        assert(result.marks.socketStart <= result.marks.channelReady)
        assert(result.marks.channelReady <= result.marks.previousEnd)
      }
      assert(result.marks.inputReady <= result.marks.previousEnd)
      assert.equal(result.same, !reconnect)
      assert(!result.mismatch)
      await page.close()
    }
  } finally {
    await browser.close()
  }
})
