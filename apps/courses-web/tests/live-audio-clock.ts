import { strict as assert } from "node:assert"
import { readFile } from "node:fs/promises"
import { test } from "node:test"
import { chromium } from "playwright"

const audio = await readFile(new URL("./live-audio.js", import.meta.url), "utf8")
const observer = await readFile(new URL("./live-observe.js", import.meta.url), "utf8")
const fakeSocket = `window.__name = fn => fn; window.WebSocket=class extends EventTarget {
  static OPEN=1;readyState=1;send(){}
};`

test("pilot audio uses one output clock and rejects drift and stale polls", async () => {
  const browser = await chromium.launch({
    channel: process.env.CHROME_CHANNEL === "chrome" ? "chrome" : undefined, headless: true,
    args: ["--mute-audio", "--disable-background-networking", "--disable-component-update",
      "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND", "--proxy-server=http://127.0.0.1:9",
      "--autoplay-policy=no-user-gesture-required"],
  })
  try {
    const context = await browser.newContext({ offline: true })
    let external = 0
    await context.route("**/*", route => { external++; return route.abort() })
    for (const reverse of [false, true]) {
      const page = await context.newPage()
      await page.addInitScript({ content: fakeSocket + (reverse ? observer + "\n" + audio : audio + "\n" + observer) })
      await page.goto("about:blank")
      const result = await page.evaluate(async () => {
        const w = window as any
        const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
        w.armTrace("personal", "^guitar$")
        const response = new Response(JSON.stringify({ messageId: "d", text: "guitar", memoryState: "ready" }))
        Object.defineProperty(response, "url", { value: "http://127.0.0.1/messages" })
        await response.json()
        const socket = new WebSocket("ws://127.0.0.1/")
        const rate = 24000, n = 8000, ctx = new AudioContext({ sampleRate: rate })
        await ctx.resume()
        const buffer = ctx.createBuffer(1, n, rate), ch = buffer.getChannelData(0)
        for (let i = rate / 10; i < n; i++) ch[i] = .15 * Math.sin(2 * Math.PI * 180 * (i - rate / 10) / rate)
        const pcm = new Int16Array(n)
        for (let i = 0; i < n; i++) pcm[i] = Math.round(ch[i] * 32768)
        let binary = ""
        for (const v of new Uint8Array(pcm.buffer)) binary += String.fromCharCode(v)
        const message = (value: object) => socket.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(value) }))
        message({ type: "course.v2.audio", playbackId: "p", deliveryId: "d", segment: 0, pcm: btoa(binary), spanEnd: 6 })
        const source = ctx.createBufferSource()
        source.buffer = buffer
        source.connect(ctx.destination)
        source.start(ctx.currentTime + .05)
        message({ type: "course.v2.audioEnd", playbackId: "p" })
        await wait(650)
        socket.send(JSON.stringify({ type: "course.v2.played", playbackId: "p", segment: 0, playedSamples: n }))
        const captured = w.latencyAudio()
        const sound = w.liveTrace.marks.sound
        const original = ctx.getOutputTimestamp.bind(ctx)
        ctx.getOutputTimestamp = () => { const stamp = original(); return { ...stamp, performanceTime: (stamp.performanceTime ?? 0) + 10 } }
        const drift = w.latencyAudio()?.origin === null && w.latencyAudio().segments.length === 1
        ctx.getOutputTimestamp = original
        await ctx.close()
        const closed = w.latencyAudio()?.origin === null
        return { captured, sound, drift, closed, complete: w.liveTrace.complete }
      })
      assert(result.complete && result.captured && result.drift && result.closed)
      assert.equal(result.captured.segments.length, 1)
      const segment = result.captured.segments[0]
      const pcm = Buffer.from(segment.pcm, "base64")
      let first = 0
      while (first < pcm.length / 2 && Math.abs(pcm.readInt16LE(first * 2)) < 33) first++
      const output = result.captured.origin + 1000 * (segment.start + first / segment.rate)
      assert(output >= result.sound - .1 && output - result.sound < 1)
      await page.close()
    }
    const page = await context.newPage()
    await page.addInitScript({ content: fakeSocket + audio + "\n" + observer })
    await page.goto("about:blank")
    const stale = await page.evaluate(async () => {
      const w = window as any
      w.armTrace("personal", "^guitar$")
      const response = new Response(JSON.stringify({ messageId: "d", text: "guitar" }))
      Object.defineProperty(response, "url", { value: "http://127.0.0.1/messages" })
      await response.json()
      const socket = new WebSocket("ws://127.0.0.1/")
      const ctx = new AudioContext({ sampleRate: 24000 })
      await ctx.resume()
      const buffer = ctx.createBuffer(1, 2400, 24000)
      buffer.getChannelData(0).fill(.1)
      socket.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({
        type: "course.v2.audio", playbackId: "p", deliveryId: "d", segment: 0,
        pcm: btoa(String.fromCharCode(...new Uint8Array(4800))), spanEnd: 6,
      }) }))
      const source = ctx.createBufferSource()
      source.buffer = buffer
      source.connect(ctx.destination)
      source.start(ctx.currentTime + .15)
      w.armTrace("personal", "^next$")
      await new Promise(resolve => setTimeout(resolve, 450))
      const absent = w.liveTrace.marks.sound === undefined
      await ctx.close()
      return absent
    })
    assert(stale)
    await page.close()
    // The legacy/interrupt observer runs without the C4 audio hook.
    const legacy = await context.newPage()
    await legacy.addInitScript({ content: fakeSocket + observer })
    await legacy.goto("about:blank")
    const interrupted = await legacy.evaluate(async () => {
      const w = window as any
      w.armTrace("interrupt")
      const socket = new WebSocket("ws://127.0.0.1/")
      const ctx = new AudioContext({ sampleRate: 24000 })
      await ctx.resume()
      socket.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({
        type: "course.v1.audio", playbackId: "p", deliveryId: "d", segment: 0, pcm: "AAA=", spanEnd: 1,
      }) }))
      const buffer = ctx.createBuffer(1, 12000, 24000)
      buffer.getChannelData(0).fill(.1)
      const source = ctx.createBufferSource()
      source.buffer = buffer
      source.connect(ctx.destination)
      source.start(ctx.currentTime + .05)
      await new Promise(resolve => setTimeout(resolve, 140))
      source.stop()
      await new Promise(resolve => setTimeout(resolve, 200))
      const result = { sound: w.liveTrace.marks.sound, stopped: w.liveTrace.marks.stopped,
        hook: w.latencyAudio }
      await ctx.close()
      return result
    })
    assert.equal(interrupted.hook, undefined)
    assert(Number.isFinite(interrupted.sound) && Number.isFinite(interrupted.stopped))
    await legacy.close()
    assert.equal(external, 0)
    await context.close()
  } finally {
    await browser.close()
  }
})
