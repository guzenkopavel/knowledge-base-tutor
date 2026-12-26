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
    clockOrigin,
    traceGeneration = 0,
    priorEnd,
    phraseBoundary = false
  const lengths = [],
    played = [],
    spans = [],
    acousticPending = []
  const readySockets = new WeakMap()
  const socketTimes = new WeakMap(), ticketTimes = new Map()
  let previousSocket, requestedScope, readinessFrame
  // Arm before the Playwright click. The browser records the actual event and
  // the first usable field, independently of automation and audio toggles.
  window.expectCourseInput = (scope) => {
    if (scope !== 'personal' && scope !== 'role') throw Error('Invalid scope')
    cancelAnimationFrame(readinessFrame)
    requestedScope = scope
    delete m.openChat
    delete m.inputReady
  }
  function checkInputReady() {
    if (!requestedScope || m.openChat === undefined) return
    const label = requestedScope === 'personal' ? 'Личное сообщение' : 'Реплика в роли'
    const field = [...document.querySelectorAll('label')].find(el =>
      el.textContent.trim() === label)?.querySelector('textarea')
    const rect = field?.getBoundingClientRect()
    if (field && !field.matches(':disabled') && rect?.width && rect.height &&
        getComputedStyle(field).visibility === 'visible') {
      m.inputReady = now()
      requestedScope = undefined
      return
    }
    cancelAnimationFrame(readinessFrame)
    readinessFrame = requestAnimationFrame(checkInputReady)
  }
  // A scheduled source must correspond to the current authenticated playback.
  window.latencyClaim = () => {
    if (!armed || trace.mismatch || !playback || !feedback) return undefined
    const item = acousticPending.shift()
    return item && item.playback === playback && item.delivery === feedback.deliveryId ? item : undefined
  }
  let kind, expected
  window.armTrace = (mode = 'feedback', pattern) => {
    clockOrigin = undefined
    traceGeneration++
    if (kind === 'preceding' && trace.complete) {
      const { openChat, inputReady, previousReady, end } = m
      for (const key of Object.keys(m)) delete m[key]
      Object.assign(m, { openChat, inputReady, previousReady, previousEnd: end })
      trace.gaps.length = lengths.length = played.length = spans.length = 0
      trace.complete = endReceived = phraseBoundary = false
      trace.memory = trace.substantive = feedback = playback = priorEnd = undefined
      trace.sameSocket = undefined
    }
    expected = pattern && new RegExp(pattern, 'iu')
    kind = mode
    armed = true
    acousticPending.length = 0
    window.latencyReset?.()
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
    if (!this.ok || !body) return body
    const path = new URL(this.url).pathname
    if ((path.endsWith('/live-calls') || path.endsWith('/live-call-preparations')) && body.callId)
      ticketTimes.set(body.callId, now())
    if (!armed) return body
    if (path.endsWith('/live-calls') || path.endsWith('/live-call-preparations')) m.ticket ??= now()
    if (/\/turns\/[^/]+(\/resolve)?$/.test(path)) receipt(body.operationId)
    if (path.endsWith('/messages') && body.messageId) {
      m.reply = now()
      feedback = { deliveryId: body.messageId, parts: [], text: body.text }
      trace.substantive = (kind === 'personal' || kind === 'role' || kind === 'preceding') && !!expected?.test(body.text)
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
      const button = e.target.closest?.('button')
      if (requestedScope && button?.textContent.trim() ===
          (requestedScope === 'personal' ? 'Лично' : 'В роли')) {
        m.openChat ??= now()
        queueMicrotask(checkInputReady)
      }
      if (armed && e.target.closest('button')?.textContent.trim() === 'Отправить') m.submit ??= now()
    },
    true,
  )
  new MutationObserver(() => {
    checkInputReady()
    if (!armed) return
    if (m.reply && feedback && document.getElementById('reply-' + feedback.deliveryId)?.getClientRects().length)
      m.screen ??= now()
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
      m.end ??= clockOrigin === undefined
        ? stamp.performanceTime - 1000 * (stamp.contextTime - priorEnd)
        : clockOrigin + 1000 * priorEnd
    }
  }
  // Share the exact mapping used for the first output mark with the PCM
  // verifier. Reject a changed context, an unfinished cursor, or drift.
  // Two milliseconds is an explicit conservative clock-consistency bound.
  window.latencyCaptureComplete = (context) => context === output && trace.complete === true && priorEnd !== undefined
  window.latencyClock = (context) => {
    if (context !== output || context.state !== 'running' || !trace.complete ||
        clockOrigin === undefined || priorEnd === undefined) return undefined
    const stamp = context.getOutputTimestamp()
    if (!Number.isFinite(stamp.performanceTime) || stamp.performanceTime <= 0 ||
        !Number.isFinite(stamp.contextTime) || stamp.contextTime < priorEnd ||
        Math.abs(stamp.performanceTime - 1000 * stamp.contextTime - clockOrigin) > 2)
      return undefined
    return clockOrigin
  }
  function incoming({ data }) {
    if (typeof data !== 'string') return
    const e = JSON.parse(data)
    if (e.type.endsWith('.ready')) {
      readySockets.set(this, now())
      const timing = socketTimes.get(this)
      if (timing) {
        timing.channelReady = readySockets.get(this)
        timing.ticket = ticketTimes.get(e.callId)
      }
    }
    if (!armed) return
    if (e.type.endsWith('.ready')) m.channelReady ??= now()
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
      const timing = socketTimes.get(this)
      if (timing) for (const key of ['socketStart', 'socketOpen', 'ticket', 'channelReady'])
        if (timing[key] !== undefined) m[key] = timing[key]
      if (kind === 'preceding') {
        previousSocket ??= this
        m.previousReady ??= readySockets.get(this)
        if (previousSocket !== this || !readySockets.has(this)) trace.mismatch = true
      } else if (previousSocket) {
        trace.sameSocket = (trace.sameSocket ?? true) && previousSocket === this &&
          readySockets.has(this) && this.readyState === WebSocket.OPEN
      }
      m.browserPCM ??= now()
      if (kind === 'interrupt' && !feedback) feedback = { deliveryId: e.deliveryId, parts: [] }
      if (trace.interrupted) trace.mismatch = true
      playback ??= e.playbackId
      if (e.playbackId !== playback || e.segment !== lengths.length || e.deliveryId !== feedback?.deliveryId)
        trace.mismatch = true
      const samples = atob(e.pcm).length / 2
      lengths.push(samples)
      acousticPending.push({ playback: e.playbackId, delivery: e.deliveryId, segment: e.segment, samples })
      spans.push(e.spanEnd)
    }
    if (e.type.endsWith('.audioEnd') && playback === e.playbackId) {
      if (kind === 'interrupt') m.audioEnd = now()
      endReceived = true
      checkEnd()
    }
  }
  window.WebSocket = class extends WebSocket {
    constructor(...args) {
      super(...args)
      const timing = { socketStart: now() }
      socketTimes.set(this, timing)
      if (armed) m.socketStart ??= now()
      this.addEventListener('open', () => {
        timing.socketOpen = now()
        if (armed) m.socketOpen ??= timing.socketOpen
      })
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
        // Mid-turn cue: the central part is actually playing after the
        // previous phrase's cursor, irrespective of provider speed or gaps.
        // Both successful A1 verdicts have two parts. Typed turns can lack
        // a separate receipt, so rely on the v2 span, not response metadata.
        if (kind === 'interrupt' && spans[e.segment - 1] > 0 && played[e.segment] > 0) {
          m.midPart ??= now()
        }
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
  const pendingStops = new Map()
  function sampleStop(context) {
    const pending = pendingStops.get(context)
    if (!pending) return
    const stamp = context.getOutputTimestamp()
    if (context.state !== 'closed' && stamp.contextTime >= pending.target && stamp.performanceTime > 0) {
      m.stopped = stamp.performanceTime - (stamp.contextTime - pending.target) * 1000
    } else if (context.state !== 'closed') return
    clearInterval(pending.timer)
    pendingStops.delete(context)
  }
  // A scope switch can close the device between polls. Sample its real
  // output cursor once more before teardown. Never use close time as C5.
  const close = AudioContext.prototype.close
  AudioContext.prototype.close = function (...args) {
    if (pendingStops.has(this)) {
      m.outputClose = now()
      m.cursorBehindMs = (pendingStops.get(this).target - this.getOutputTimestamp().contextTime) * 1000
    }
    sampleStop(this)
    return close.apply(this, args)
  }
  AudioBufferSourceNode.prototype.stop = function (...args) {
    const result = stop.apply(this, args)
    m.stopTrigger ??= now()
    if (kind !== 'interrupt' || !starts.has(this)) return result
    const context = this.context
    const start = starts.get(this)
    const target = Math.min(start + this.buffer.duration, context.currentTime)
    if (target <= start) return result
    m.stopCall ??= now()
    const pending = pendingStops.get(context)
    if (pending) pending.target = Math.max(pending.target, target)
    else pendingStops.set(context, { target, timer: setInterval(() => sampleStop(context), 5) })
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
      const generation = traceGeneration
      const poll = setInterval(() => {
        const cursor = context.getOutputTimestamp()
        if ((window.latencyAudio && generation !== traceGeneration) ||
            context.state === 'closed' || trace.interrupted || m.sound) clearInterval(poll)
        else if (cursor.contextTime > target && cursor.performanceTime > 0) {
          if (window.latencyAudio && kind !== 'interrupt') {
            clockOrigin = cursor.performanceTime - 1000 * cursor.contextTime
            m.sound = clockOrigin + 1000 * target
          } else {
            m.sound = cursor.performanceTime - 1000 * (cursor.contextTime - target)
          }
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
