import { base64ToInt16, preparePcmSource, stopPcmSource } from '@voice/voice-protocol/browser-audio'
import { courseOutput, type CourseOutput, type CourseControl } from '@voice/voice-protocol/course-v1'
import * as live from '@voice/voice-protocol/course-v2'
import worklet from '../../voice-web/public/capture-worklet.js?url&no-inline'
import type { Call } from './lesson-api'

type Audio = Extract<CourseOutput, { type: 'course.v1.audio' }>
export type Speech = Extract<
  CourseOutput,
  { type: 'course.v1.start' | 'course.v1.partial' | 'course.v1.final' }
>
export type Voice = 'auto' | 'en' | 'ru'
interface Hooks {
  input: (event: Speech) => void
  playing: (active: boolean) => void
  listening: (active: boolean) => void
  speechFailed?: () => void
  failed: (reason: string) => void
}
interface Segment {
  source: AudioBufferSourceNode
  start: number
  samples: number
  rate: number
  index: number
}
export function playedAt(segment: Pick<Segment, 'start' | 'samples' | 'rate'>, clock: number) {
  return Math.max(0, Math.min(segment.samples, Math.floor((clock - segment.start) * segment.rate)))
}

// One disposable call per lease. Never reuse a ticket or resume input on reconnect.
export class LessonCall {
  private context = new AudioContext()
  private socket?: WebSocket
  private stream?: MediaStream
  private capture?: AudioWorkletNode
  private closed = false
  private v2 = false
  private request?: string
  private held?: number
  private lastOffset = 0
  private playing?: string
  private delivery?: string
  private nextIndex = 0
  private ended = false
  private startAt = 0
  private segments: Segment[] = []
  private timer?: number
  private stopPosition?: number
  private ready = false
  constructor(private hooks: Hooks) {
    this.context.resume().catch((e) => this.fail(e?.name === 'NotAllowedError' ? 'autoplay' : 'audio'))
  }
  async connect({ url, callId, ticket }: Call) {
    if (this.closed) return
    const target = new URL(url)
    if (
      !['127.0.0.1', 'localhost', '[::1]'].includes(target.hostname) ||
      !['ws:', 'wss:'].includes(target.protocol) ||
      target.search ||
      target.username ||
      target.password
    )
      throw new Error('Invalid voice origin')
    if (!['/course.v1','/course.v2'].includes(target.pathname)) throw new Error('Invalid voice route')
    this.v2 = target.pathname === '/course.v2'
    const socket = (this.socket = new WebSocket(url))
    await new Promise<void>((resolve, reject) => {
      const timeout = window.setTimeout(() => reject(new Error('timeout')), 10000)
      socket.onopen = () => this.send({ type: 'course.v1.open', callId, ticket })
      socket.onmessage = ({ data }) => {
        if (this.closed) return
        try {
          const wire = JSON.parse(data)
          if (!this.ready) {
            const e = this.v2 ? live.courseOutput.parse(wire) : courseOutput.parse(wire)
            if ((e.type !== 'course.v1.ready' && e.type !== 'course.v2.ready') || e.callId !== callId)
              throw new Error('invalid admission')
            this.ready = true
            clearTimeout(timeout)
            resolve()
          } else if (this.v2) this.receiveLive(live.courseOutput.parse(wire))
          else this.receive(courseOutput.parse(wire))
        } catch {
          this.fail('protocol')
        }
      }
      socket.onclose = socket.onerror = () => {
        clearTimeout(timeout)
        reject(new Error('closed'))
        this.fail('disconnect')
      }
    })
  }
  private send(message: CourseControl | live.CourseControl) {
    if (this.socket?.readyState !== WebSocket.OPEN) return
    const wire = this.v2 && message.type.startsWith('course.v1.')
      ? live.courseControl.parse({ ...message, type: message.type.replace('v1', 'v2') })
      : message
    this.socket.send(JSON.stringify(wire))
  }
  private fail(code: string) {
    if (this.closed) return
    this.close()
    this.hooks.failed(code)
  }
  async listen(deviceId?: string) {
    if (this.closed || this.stream) return
    this.stop()
    const stream = await navigator.mediaDevices.getUserMedia({
      // Keep timbre stable across a pause. Adaptive gain and suppression
      // can transform adjacent short fragments differently for the guard.
      audio: {
        ...(this.v2
          ? { channelCount: 1, echoCancellation: true, noiseSuppression: false, autoGainControl: false }
          : { channelCount: 1, echoCancellation: true, noiseSuppression: true }),
        ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
      },
    })
    if (this.closed) {
      stream.getTracks().forEach((t) => t.stop())
      return
    }
    this.stream = stream
    const context = this.context
    await context.resume()
    if (!this.capture) {
      await context.audioWorklet.addModule(worklet)
      if (this.closed || this.stream !== stream) return
      this.capture = new AudioWorkletNode(context, 'capture-processor', { numberOfOutputs: 0 })
    }
    const source = context.createMediaStreamSource(stream)
    this.capture.port.onmessage = ({ data }) => {
      if (data.type === 'speech' && this.stream === stream && this.v2 && this.delivery) {
        this.hold()
        return
      }
      if (
        this.closed ||
        this.stream !== stream ||
        data.type !== 'pcm' ||
        this.socket?.readyState !== WebSocket.OPEN
      )
        return
      if (this.socket.bufferedAmount > 96000) {
        this.fail('disconnect')
        return
      }
      this.socket.send(data.pcm)
    }
    stream.getAudioTracks()[0].onended = () => this.fail('microphone')
    this.send({ type: 'course.v1.mute', muted: false })
    source.connect(this.capture)
    this.hooks.listening(true)
  }
  mute() {
    if (!this.stream) return
    this.stream.getTracks().forEach((t) => t.stop())
    this.stream = undefined
    if (this.capture) {
      this.capture.port.onmessage = null
      this.capture.port.close()
      this.capture.disconnect()
      this.capture = undefined
    }
    this.send({ type: 'course.v1.mute', muted: true })
    this.hooks.listening(false)
  }
  speak(deliveryId: string, voice: Voice, contentRev: string) {
    if (this.closed) return
    this.stop()
    if (this.context.state !== 'running') return this.fail('autoplay')
    this.delivery = deliveryId
    this.hooks.playing(true)
    if (this.v2) {
      this.request = crypto.randomUUID()
      this.send({ type: 'course.v2.speak', requestId: this.request, deliveryId, contentRev, voice })
    } else this.send({ type: 'course.v1.speak', deliveryId, voice })
  }
  // Capture stays alive. Once locally held, content cannot be resumed without a fresh grant.
  private hold() {
    if (this.held !== undefined) return
    this.report(true)
    this.silence()
    this.held = window.setTimeout(() => this.stop(), 250)
  }
  private silence() {
    for (const { source } of this.segments) {
      stopPcmSource(source)
    }
    if (this.v2 && this.segments.length) this.stopPosition = this.context.currentTime
    this.segments = []
  }
  private receiveLive(e: live.CourseOutput) {
    if ('requestId' in e && e.requestId && e.requestId !== this.request) return
    if ('playbackId' in e && this.playing && e.playbackId !== this.playing) return
    switch (e.type) {
      case 'course.v2.speaking':
        this.playing = e.playbackId
        break
      case 'course.v2.audio':
        if (this.held !== undefined) return
        if (e.deliveryId !== this.delivery || !this.playing || this.ended) return this.fail('protocol')
        this.queue(e)
        break
      case 'course.v2.audioEnd':
        if (this.held !== undefined || !this.playing) return
        this.ended = true
        this.report(false)
        break
      case 'course.v2.interrupted':
        this.stop(false)
        break
      case 'course.v2.error':
        if(e.code==='tts' && this.hooks.speechFailed){
          this.stop(false)
          this.hooks.speechFailed()
          break
        }
        this.fail(e.code)
        break
      case 'course.v2.start':
        this.stop()
        this.hooks.input({ ...e, type: 'course.v1.start' })
        break
      case 'course.v2.partial':
        this.hooks.input({ ...e, type: 'course.v1.partial' })
        break
      case 'course.v2.final':
        this.hooks.input({ ...e, type: 'course.v1.final' })
        break
    }
  }
  private receive(e: CourseOutput) {
    switch (e.type) {
      case 'course.v1.audio':
        if (e.deliveryId === this.delivery) this.queue(e)
        break
      case 'course.v1.audioEnd':
        if (e.playbackId === this.playing) {
          this.ended = true
          this.report(false)
        }
        break
      case 'course.v1.interrupted':
        if (!this.playing || this.playing === e.playbackId) this.stop(false)
        break
      case 'course.v1.error':
        this.fail(e.code)
        break
      case 'course.v1.start':
      case 'course.v1.partial':
      case 'course.v1.final':
        this.hooks.input(e)
        break
    }
  }
  private queue(e: Audio | Extract<live.CourseOutput, {type:'course.v2.audio'}>) {
    this.playing ??= e.playbackId
    if (e.playbackId !== this.playing || e.segment < this.nextIndex) return
    if (e.segment !== this.nextIndex++) {
      this.fail('protocol')
      return
    }
    const pcm = base64ToInt16(e.pcm)
    if (!pcm.length) return this.fail('protocol')
    const { source, startAt: start, endAt } = preparePcmSource(
      this.context, this.context.destination, pcm, e.sampleRate, this.startAt, 0.025, true
    )
    source.start(start)
    this.startAt = endAt
    this.segments.push({ source, start, samples: pcm.length, rate: e.sampleRate, index: e.segment })
    this.timer ??= window.setInterval(() => this.report(false), 25)
  }
  // Only the output cursor is evidence. Queued and decoded segments do not count.
  private report(stopping: boolean) {
    if (!this.playing) return
    const clock = this.context.getOutputTimestamp().contextTime ?? 0
    while (this.segments.length) {
      const part = this.segments[0]
      const playedSamples = playedAt(part, clock)
      if (playedSamples < part.samples && !stopping) break
      if (playedSamples > this.lastOffset) {
        const cursor = { playbackId: this.playing, segment: part.index, playedSamples }
        if (this.request) this.send({ type: 'course.v2.played', requestId: this.request, ...cursor })
        else this.send({ type: 'course.v1.played', ...cursor })
        this.lastOffset = playedSamples
      }
      if (playedSamples < part.samples) break
      this.lastOffset = 0
      this.segments.shift()
    }
    if (this.ended && !this.segments.length && !stopping) this.stop(false)
  }
  // A terminal frame is ordered after any in-flight PCM on this socket.
  // Silence immediately, then allow the peer to observe the transport stop.
  revokeOutput(): Promise<void> | undefined {
    const socket = this.socket
    const request = this.request
    if (!socket || !this.v2 || !request) return
    const drained = new Promise<void>((resolve) => {
      const done = () => {
        window.clearTimeout(timer)
        socket.removeEventListener('message', terminal)
        socket.removeEventListener('close', done)
        resolve()
      }
      const terminal = (event: MessageEvent) => {
        try {
          const frame = live.courseOutput.parse(JSON.parse(event.data))
          if ((frame.type === 'course.v2.interrupted' || frame.type === 'course.v2.error') &&
              frame.requestId === request) done()
        } catch { /* The main socket handler rejects invalid frames. */ }
      }
      const timer = window.setTimeout(done, 1000)
      socket.addEventListener('message', terminal)
      socket.addEventListener('close', done)
    })
    this.stop()
    return drained
  }
  stop(notify = true) {
    if (!this.delivery) return
    clearInterval(this.timer)
    this.timer = undefined
    clearTimeout(this.held)
    this.held = undefined
    this.report(true)
    this.silence()
    this.delivery = this.playing = undefined
    this.nextIndex = this.startAt = 0
    this.ended = false
    if (notify) {
      if (this.request) this.send({ type: 'course.v2.stop', requestId: this.request })
      else this.send({ type: 'course.v1.stop' })
    }
    this.request = undefined
    this.lastOffset = 0
    this.hooks.playing(false)
  }
  close() {
    if (this.closed) return
    this.closed = true
    this.stop()
    this.mute()
    this.socket?.close()
    // A scope switch immediately after stop must not tear down the device
    // while already-rendered frames are still leaving the output buffer.
    // Sources, capture and socket are already detached. No more receipts.
    const output = this.context
    const position = this.stopPosition
    // Device latency can exceed the 300 ms C5 target. Keep the clock
    // observable past that target, without delaying the next call.
    const deadline = performance.now() + 500
    function release() {
      if (position !== undefined && output.state === 'running' &&
          performance.now() < deadline && (output.getOutputTimestamp().contextTime ?? 0) < position) {
        window.setTimeout(release, 8)
        return
      }
      void output.close()
    }
    release()
  }
}
