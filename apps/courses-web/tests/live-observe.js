// Loaded via Playwright init script in the synthetic pilot only. No request
// bodies, tokens, operation IDs, transcript or PCM leave the page.
;(() => {
  const trace = (window.liveTrace = { marks: {}, gaps: [], capture: [], anchors: [] })
  const m = trace.marks
  const now = () => performance.now()
  let armed = false,
    operation,
    feedback,
    playback,
    endReceived = false
  let output,
    priorEnd,
    phraseBoundary = false
  const lengths = [],
    played = [],
    spans = []
  let kind, expected
  window.armTrace = (mode = 'feedback', pattern) => {
    expected = pattern && new RegExp(pattern, 'iu')
    kind = mode
    armed = true
  }
  function receipt(id) {
    if (!id) return
    operation ??= id
    if (id !== operation) trace.mismatch = true
    m.receipt ??= now()
  }
  const json = Response.prototype.json
  Response.prototype.json = async function () {
    const body = await json.call(this)
    if (!armed || !this.ok || !body) return body
    const path = new URL(this.url).pathname
    if (/\/turns\/[^/]+(\/resolve)?$/.test(path)) receipt(body.operationId)
    if (path.endsWith('/messages') && body.messageId) {
      m.reply = now()
      feedback = { deliveryId: body.messageId, parts: [], text: body.text }
      trace.substantive = (kind === 'personal' || kind === 'role') && !!expected?.test(body.text)
      trace.memory = body.memoryState
    }
    if (operation) {
      const op = body.operation ?? body
      if (
        (op.operationId === operation && op.state === 'confirmed' && op.result) ||
        (/\/enrollments\/[^/]+$/.test(path) && !body.pendingOperation && body.feedback)
      ) {
        m.verdict ??= now()
      }
      if (path.endsWith('/feedback-deliveries')) feedback = body
    }
    return body
  }
  document.addEventListener(
    'click',
    (e) => {
      if (armed && e.target.closest('button')?.textContent.trim() === 'Отправить') m.submit ??= now()
    },
    true,
  )
  new MutationObserver(() => {
    if (!armed) return
    if (m.final && document.querySelector('textarea:enabled')?.value) m.review ??= now()
    if (
      m.receipt &&
      [...document.querySelectorAll('h1,h2,h3,h4')].some(
        (el) => el.textContent.match(/Результат попытки|Курс завершён/) && el.getClientRects().length,
      )
    ) {
      m.screen ??= now()
    }
  }).observe(document, { subtree: true, attributes: true, childList: true, characterData: true })
  function checkEnd() {
    if (endReceived && lengths.length && lengths.every((n, i) => played[i] === n)) {
      const stamp = output?.getOutputTimestamp()
      if (!stamp || !stamp.performanceTime || stamp.contextTime < priorEnd || priorEnd === undefined) return
      trace.complete = true
      m.end ??= stamp.performanceTime - 1000 * (stamp.contextTime - priorEnd)
    }
  }
  function incoming({ data }) {
    if (!armed || typeof data !== 'string') return
    const e = JSON.parse(data)
    if (e.type.endsWith('.start')) {
      m.start ??= now()
      m.detected ??= m.start
    }
    if (e.type.endsWith('.partial')) m.partial ??= now()
    if (e.type.endsWith('.final')) {
      m.final ??= now()
      trace.manual = e.decision?.status === 'review'
      receipt(e.decision?.operationId)
    }
    if (e.type.endsWith('.error')) trace.denied = true
    if (e.type.endsWith('.interrupted')) {
      trace.interrupted = true
      m.interrupted = now()
    }
    if (e.type.endsWith('.audio')) {
      if (kind === 'interrupt') feedback = { deliveryId: e.deliveryId, parts: [] }
      if (trace.interrupted) trace.mismatch = true
      playback ??= e.playbackId
      if (e.playbackId !== playback || e.segment !== lengths.length || e.deliveryId !== feedback?.deliveryId)
        trace.mismatch = true
      lengths.push(atob(e.pcm).length / 2)
      spans.push(e.spanEnd)
    }
    if (e.type.endsWith('.audioEnd') && playback === e.playbackId) {
      endReceived = true
      checkEnd()
    }
  }
  window.WebSocket = class extends WebSocket {
    constructor(...args) {
      super(...args)
      this.addEventListener('message', incoming)
    }
  }
  const send = WebSocket.prototype.send
  WebSocket.prototype.send = function (raw) {
    if (armed && typeof raw === 'string') {
      const e = JSON.parse(raw)
      if (e.type.endsWith('.speak')) m.speak = now()
      if (e.type.endsWith('.mute') && !e.muted) m.listen = now()
      if (e.type.endsWith('.played') && e.playbackId === playback) {
        played[e.segment] = e.playedSamples
        checkEnd()
      }
    } else if (armed && !m.final) {
      const samples =
        raw instanceof ArrayBuffer
          ? new Int16Array(raw)
          : new Int16Array(raw.buffer, raw.byteOffset, raw.byteLength / 2)
      for (let i = 0; i + 240 <= samples.length; i += 240) {
        let energy = 0
        for (let j = i; j < i + 240; j++) energy += samples[j] ** 2
        trace.capture.push(Math.sqrt(energy / 240))
      }
      trace.anchors.push(now() - trace.capture.length * 10)
    }
    return send.call(this, raw)
  }
  const stop = AudioBufferSourceNode.prototype.stop
  const starts = new WeakMap()
  AudioBufferSourceNode.prototype.stop = function (...args) {
    const result = stop.apply(this, args)
    m.stopTrigger ??= now()
    if (kind !== 'interrupt' || !starts.has(this)) return result
    const context = this.context
    const start = starts.get(this)
    const target = Math.min(start + this.buffer.duration, context.currentTime)
    if (target <= start) return result
    m.stopCall ??= now()
    const timer = setInterval(() => {
      const stamp = context.getOutputTimestamp()
      if (context.state === 'closed') clearInterval(timer)
      else if (stamp.contextTime >= target && stamp.performanceTime > 0) {
        m.stopped = Math.max(m.stopped ?? 0, stamp.performanceTime - (stamp.contextTime - target) * 1000)
        clearInterval(timer)
      }
    }, 5)
    return result
  }
  const start = AudioBufferSourceNode.prototype.start
  AudioBufferSourceNode.prototype.start = function (...args) {
    const result = start.apply(this, args)
    if (!armed || !feedback || !lengths.length) return result
    m.firstScheduled ??= now()
    const context = this.context
    output = context
    const onset = args[0]
    starts.set(this, onset)
    if (m.stopCall) trace.mismatch = true
    const samples = this.buffer.getChannelData(0)
    const first = samples.findIndex((v) => Math.abs(v) >= 0.001)
    // Source times share one AudioContext clock. Only accept the trace if
    // every segment later has a full cursor AND the final output clock crosses
    // priorEnd. Natural pauses inside decoded PCM are never counted here.
    if (priorEnd !== undefined && !phraseBoundary && onset > priorEnd) {
      trace.gaps.push(1000 * (onset - priorEnd))
    }
    priorEnd = onset + this.buffer.duration
    phraseBoundary =
      feedback.parts.some(
        (p) => (p.end === spans.at(-1) || p.end + 1 === spans.at(-1)) && /[.!?]$/.test(p.text),
      ) && spans.at(-1) !== spans.at(-2)
    if (first >= 0 && !m.sound) {
      const target = onset + first / this.buffer.sampleRate
      m.firstPCM ??= now()
      const poll = setInterval(() => {
        const cursor = context.getOutputTimestamp()
        if (context.state === 'closed' || trace.interrupted || m.sound) clearInterval(poll)
        else if (cursor.contextTime > target && cursor.performanceTime > 0) {
          m.sound = cursor.performanceTime - 1000 * (cursor.contextTime - target)
          // The first segment must begin with a substantive feedback part.
          if (
            (trace.substantive && !trace.mismatch && playback && lengths.length) ||
            (feedback.parts[0]?.start === 0 &&
              ['achievement', 'correction', 'completion'].includes(feedback.parts[0].kind))
          )
            m.content = m.sound
          clearInterval(poll)
        }
      }, 8)
    }
    return result
  }
})()
