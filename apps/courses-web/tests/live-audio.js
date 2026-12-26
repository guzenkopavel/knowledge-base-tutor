// Synthetic pilot only. PCM and identifiers remain inside the test process.
;(() => {
  let segments = [], context, samples = 0, invalid = false
  window.latencyReset = () => {
    segments = []
    context = undefined
    samples = 0
    invalid = false
  }
  const start = AudioBufferSourceNode.prototype.start
  AudioBufferSourceNode.prototype.start = function (...args) {
    // A late read of currentTime can move a scheduled start forward by a
    // render quantum. Only retain an explicitly future scheduled start.
    const before = this.context.currentTime
    const scheduled = args[0]
    const result = start.apply(this, args)
    const claim = window.latencyClaim?.()
    if (!claim) return result
    if (!Number.isFinite(scheduled) || scheduled < before) {
      invalid = true
      return result
    }
    const buffer = this.buffer
    if (!buffer || buffer.length !== claim.samples || samples + buffer.length > buffer.sampleRate * 60 ||
        (context && context !== this.context) ||
        (segments.length && (claim.playback !== segments[0].playback ||
          claim.delivery !== segments[0].delivery || claim.segment !== segments.length))) {
      invalid = true
      return result
    }
    context = this.context
    const channel = buffer.getChannelData(0)
    const pcm = new Int16Array(channel.length)
    for (let i = 0; i < channel.length; i++) pcm[i] = Math.max(-32768, Math.min(32767, Math.round(channel[i] * 32768)))
    const bytes = new Uint8Array(pcm.buffer)
    let binary = ''
    for (let i = 0; i < bytes.length; i += 8192)
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192))
    segments.push({ ...claim, start: scheduled,
      rate: buffer.sampleRate, pcm: btoa(binary) })
    samples += buffer.length
    return result
  }
  window.latencyAudio = () => {
    const origin = context && window.latencyClock?.(context)
    if (invalid || !context || !window.latencyCaptureComplete?.(context) || !segments.length) return undefined
    return { origin: Number.isFinite(origin) ? origin : null,
      sound: Number.isFinite(window.liveTrace?.marks.sound) ? window.liveTrace.marks.sound : null, segments }
  }
})()
