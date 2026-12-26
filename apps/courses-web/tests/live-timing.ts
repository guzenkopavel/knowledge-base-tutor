export interface Trace {
  marks: Record<string, number>
  gaps: number[]
  capture: number[]
  anchors: number[]
  interrupted?: boolean
  denied?: boolean
  manual?: boolean
  complete?: boolean
  mismatch?: boolean
}

// 10 ms bins at 48 kHz (file) and 24 kHz (actual capture). Match the complete
// speech envelope, not the last noisy microphone packet or the server endpoint.
export function reference(pcm: Int16Array) {
  const bins = []
  let last = -1,
    first = -1
  for (let i = 0; i + 480 <= pcm.length; i += 480) {
    let energy = 0
    for (let j = i; j < i + 480; j++) {
      energy += pcm[j] ** 2
      if (Math.abs(pcm[j]) >= 32) {
        last = j
        if (first < 0) first = j
      }
    }
    bins.push(Math.sqrt(energy / 480))
  }
  if (last < 0) throw Error('No speech in synthetic WAV')
  return { bins: bins.slice(0, 1 + Math.floor(last / 480)), start: first / 48, end: last / 48 }
}

export function locate(trace: Trace, wav: ReturnType<typeof reference>) {
  const norm = wav.bins.reduce((n, v) => n + v * v, 0)
  let score = 0
  let offset = 0
  for (let pos = 0; pos + wav.bins.length <= trace.capture.length; pos++) {
    let dot = 0,
      power = 0
    for (let i = 0; i < wav.bins.length; i++) {
      const sample = trace.capture[pos + i]
      dot += sample * wav.bins[i]
      power += sample * sample
    }
    const similarity = dot / Math.sqrt(power * norm)
    if (similarity > score) {
      score = similarity
      offset = pos * 10
    }
  }
  if (score < 0.75 || !trace.anchors.length) return { score }
  // Earliest packet arrival minus cumulative duration removes main-thread
  // queueing. Report the observed clock spread separately.
  const origin = Math.min(...trace.anchors)
  return {
    score,
    speechStart: origin + offset + wav.start,
    speechEnd: origin + offset + wav.end,
    spread: Math.max(...trace.anchors) - origin,
  }
}

export function summarize(trace: Trace, mode: string, wav: ReturnType<typeof reference>) {
  const { score, speechStart, speechEnd, spread } = locate(trace, wav)
  const marks: Record<string, number | undefined> = { ...trace.marks, speechStart, speechEnd }
  const since = (from?: number, to?: number) =>
    from === undefined || to === undefined || to < from ? undefined : to - from
  const start = mode === 'review' ? marks.submit : speechEnd
  return {
    marks,
    gaps: trace.gaps,
    score,
    spread,
    c1: since(speechEnd, mode === 'review' ? marks.review : marks.receipt),
    c2: since(marks.verdict, marks.content),
    c3: since(marks.receipt, marks.verdict),
    editing: since(marks.review, marks.submit),
    toScreen: since(start, marks.screen),
    toContent: since(start, marks.content),
    fullWait: since(speechEnd, marks.content),
  }
}

const timestamp = (n: number | undefined): n is number =>
  typeof n === 'number' && Number.isFinite(n) && n >= 0

// A completed cursor and the first useful audible part are separate evidence.
// Keep partial measurements visible, but never classify them as a passing turn.
export function feedbackEvidence(trace: Trace, sample: ReturnType<typeof summarize>, mode: string) {
  if (trace.denied) return 'denied'
  if (trace.interrupted) return 'cancelled'
  if (trace.mismatch) return 'error'
  const m = sample.marks
  const ordered = (...values: (number | undefined)[]) =>
    values.every(timestamp) && values.every((n, i) => !i || n! >= values[i - 1]!)
  if (mode !== 'review' && mode !== 'auto') return 'lost'
  if (trace.manual !== (mode === 'review')) return 'lost'
  const submission = mode === 'review'
    ? ordered(m.speechEnd, m.review, m.submit, m.receipt)
    : ordered(m.speechEnd, m.receipt)
  if (!submission || !ordered(m.receipt, m.verdict, m.screen)) return 'lost'
  if (!trace.complete || !ordered(m.verdict, m.content, m.end) ||
      !timestamp(sample.c1) || !timestamp(sample.c2) || !timestamp(sample.c3)) return 'lost'
  return 'ok'
}

// A negative signed delta is possible when the device stopped before the
// server detected the interruption. Missing output evidence stays unknown.
export function interruptMetrics(trace: Trace, source: 'voice' | 'button' | 'before') {
  const m = trace.marks
  const ordered = (...values: (number | undefined)[]) =>
    values.every(timestamp) && values.every((n, i) => !i || n! >= values[i - 1]!)
  if (trace.denied || trace.mismatch || !trace.interrupted ||
      !ordered(m.interruptStart, m.detected)) return { valid: false as const }
  if (source === 'before')
    return { valid: m.firstScheduled === undefined && m.sound === undefined }
  if (!ordered(m.sound, m.interruptStart, m.stopCall, m.stopped) ||
      (source === 'button' && !ordered(m.detected, m.stopCall, m.listen)))
    return { valid: false as const }
  const signedStopDeltaMs = m.stopped - m.detected
  return {
    valid: true as const,
    c5: Math.max(0, signedStopDeltaMs),
    signedStopDeltaMs,
    detection: m.detected - m.interruptStart,
    endToStop: m.stopped - m.interruptStart,
  }
}

// The same stimuli and expected credit are used for both engines and modes.
export function feedbackCase(hotel: boolean, trial: string | undefined) {
  if (trial === 'error') return hotel
    ? { scenario:'A06', text:'Could I have one towel, please?', credit:['polite-request'] }
    : { scenario:'A03', text:'Could I have water, please?', credit:[] }
  if (trial === 'help') return hotel
    ? { scenario:'hotel-assisted', text:'Can I have two towels, please?', credit:[] }
    : { scenario:'A04', text:'Can I have tea, please?', credit:[] }
  if (trial && trial !== 'success') throw Error('Unknown feedback trial')
  return hotel
    ? { scenario:'A07', text:'Can I have two towels, please?', credit:['polite-request','quantity'] }
    : { scenario:'A02', text:'Could I get a cup of tea, please?', credit:['polite-request'] }
}
