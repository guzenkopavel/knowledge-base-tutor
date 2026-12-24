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
  const { score, speechEnd, spread } = locate(trace, wav)
  const marks: Record<string, number | undefined> = { ...trace.marks, speechEnd }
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
  }
}
