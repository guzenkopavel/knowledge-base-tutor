/** Standalone local Chrome test. No pilot services or external calls. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { Playback } from './latency-memory-voice-logic.ts'
import { PlaybackWindow } from '../../../services/voice-api/src/playback-window.ts'

test('Chrome local output cursor survives a packet gap and stops in the measured window', async t => {
  const { chromium } = await import('playwright')
  const { existsSync } = await import('node:fs')
  const executable = process.env.PLAYWRIGHT_CHROME_PATH ||
    (process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : '')
  if (!executable || !existsSync(executable)) { t.skip('Local Chrome unavailable'); return }
  const browser = await chromium.launch({executablePath:executable,
    args:['--autoplay-policy=no-user-gesture-required','--disable-background-networking','--disable-component-update','--disable-sync','--mute-audio','--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://127.0.0.1:9','--no-first-run']})
  const p = new Playback(), rate = 24000
  const controller = new AbortController()
  let authorized = 0, sent = 0, sawGap = false, maximumQueuedMs = 0
  let flow:PlaybackWindow | undefined
  const pcm = new Int16Array(rate * 3)
  for (let i=0;i<pcm.length;i++) pcm[i] = Math.round(2500*Math.sin(2*Math.PI*220*i/rate))
  try {
    const context = await browser.newContext({offline:true})
    await context.route("**/*", route => route.abort())
    const page = await context.newPage()
    // Playwright intercepts the socket. The real protected window emits
    // 100 ms packets, with a delayed third authorization to create a gap.
    await page.routeWebSocket('ws://127.0.0.1:38451/course.v2', ws => {
      const emit = (frame:object) => {
        p.accept(frame as Record<string,unknown>)
        ws.send(JSON.stringify(frame))
      }
      ws.onMessage(raw => {
        const e = JSON.parse(raw.toString())
        p.accept(e)
        if (e.type === 'course.v2.speak') {
          flow = new PlaybackWindow(controller.signal, chunk => {
            assert.equal(authorized, sent+1)
            emit({type:'course.v2.audio',requestId:'r',playbackId:'p',deliveryId:'d',
              segment:sent++,sampleRate:chunk.sampleRate,pcm:chunk.pcm})
            const queued = sent*100 - p.cursor/(rate/1000)
            maximumQueuedMs = Math.max(maximumQueuedMs, queued)
            assert(queued <= 200.001)
          })
          void flow.write({pcm:Buffer.from(pcm.buffer).toString('base64'),sampleRate:rate,
            segmentId:0,text:''}, undefined, async () => {
            if (authorized === 2) await new Promise(resolve => setTimeout(resolve,700))
            authorized++
          }, 100).then(() => {
            if (!p.stopped) emit({type:'course.v2.audioEnd',requestId:'r',playbackId:'p'})
          }).catch(() => { if (!p.stopped) p.invalid = true })
        } else if (e.type === 'course.v2.played') {
          flow?.progress(p.cursor/(rate/1000))
          if (p.cursor === p.total && p.frames.length === 2) sawGap = !p.complete
        } else if (e.type === 'course.v2.stop') flow?.close()
      })
    })
    await page.setContent('<button id="start">Start</button><div class="voice-actions"><button id="stop">Остановить</button></div>')
    await page.addScriptTag({content: `
      let ctx, socket, next = 0, segment = 0
      const parts = []
      let timer = 0
      const send = (e) => socket.send(JSON.stringify(e))
      const report = () => {
        const clock = ctx.getOutputTimestamp().contextTime || 0
        while (segment < parts.length) {
          const part = parts[segment]
          const n = Math.max(0,Math.min(part.length,Math.floor((clock-part.start)*24000)))
          if (n > 0) send({type:'course.v2.played',requestId:'r',playbackId:'p',segment,playedSamples:n})
          if (n < part.length) break
          segment++
        }
      }
      document.querySelector('#start').onclick = () => {
        ctx = new AudioContext()
        socket = new WebSocket('ws://127.0.0.1:38451/course.v2')
        socket.onopen = () => send({type:'course.v2.speak',requestId:'r',deliveryId:'d'})
        socket.onmessage = event => {
          const e = JSON.parse(event.data)
          const bytes = Uint8Array.from(atob(e.pcm),c => c.charCodeAt(0))
          const pcm = new Int16Array(bytes.buffer)
          const buffer = ctx.createBuffer(1,pcm.length,24000)
          const channel = buffer.getChannelData(0)
          for (let i=0;i<pcm.length;i++) channel[i] = pcm[i]/32768
          const source = ctx.createBufferSource()
          source.buffer = buffer
          source.connect(ctx.destination)
          const start = Math.max(next,ctx.currentTime+.025)
          parts.push({start,length:pcm.length})
          source.start(start)
          next = start + buffer.duration
          if (!timer) timer = window.setInterval(report,20)
        }
      }
      document.querySelector('#stop').onclick = () => {
        report()
        clearInterval(timer)
        send({type:'course.v2.stop',requestId:'r'})
        void ctx.close()
      }
    `})
    await page.getByRole('button',{name:'Start'}).click()
    const deadline = Date.now()+10000
    while (!p.interruptionWindow && Date.now()<deadline) {
      assert(!p.invalid && !p.complete)
      await new Promise(resolve => setTimeout(resolve,10))
    }
    assert(sawGap,'first packet must not be mistaken for end')
    assert(p.interruptionWindow,'actual output cursor and buffered remainder required')
    const stop = page.locator('.voice-actions').getByRole('button',{name:'Остановить',exact:true})
    assert(await stop.isVisible())
    await stop.click()
    for (let i=0;i<100 && !p.stopped;i++) await new Promise(resolve => setTimeout(resolve,10))
    assert(p.stopped && p.stoppedPartial && !p.invalid)
    assert(maximumQueuedMs <= 200.001)
    assert(authorized >= sent && sent >= 10)
  } finally { controller.abort(); flow?.close(); await browser.close() }
})
