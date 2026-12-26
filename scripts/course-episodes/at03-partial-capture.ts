// Episode-only observer. Unlike the full-output C4 observer, this can return
// an authenticated, scheduled prefix before audioEnd. No new wire messages.
export const partialCapture = String.raw`
;(() => {
  let segments = [], context, samples = 0, invalid = false
  const reset = window.latencyReset
  window.latencyReset = () => {
    reset?.()
    segments = []; context = undefined; samples = 0; invalid = false
  }
  const start = AudioBufferSourceNode.prototype.start
  AudioBufferSourceNode.prototype.start = function (...args) {
    const claimFn = window.latencyClaim
    let claim
    window.latencyClaim = () => { claim = claimFn?.(); return claim }
    const before = this.context.currentTime
    let result
    try { result = start.apply(this, args) } finally { window.latencyClaim = claimFn }
    if (!claim) return result
    const scheduled = args[0], buffer = this.buffer
    if (!Number.isFinite(scheduled) || scheduled < before || !buffer ||
        buffer.length !== claim.samples || samples + buffer.length > buffer.sampleRate * 60 ||
        (context && context !== this.context) ||
        (segments.length && (claim.playback !== segments[0].playback ||
          claim.delivery !== segments[0].delivery || claim.segment !== segments.length)) ||
        (!segments.length && claim.segment !== 0)) {
      invalid = true
      return result
    }
    context = this.context
    const channel = buffer.getChannelData(0), pcm = new Int16Array(channel.length)
    for (let i = 0; i < channel.length; i++)
      pcm[i] = Math.max(-32768, Math.min(32767, Math.round(channel[i] * 32768)))
    const bytes = new Uint8Array(pcm.buffer)
    let binary = ''
    for (let i = 0; i < bytes.length; i += 8192)
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192))
    segments.push({ ...claim, start: scheduled, rate: buffer.sampleRate, pcm: btoa(binary) })
    samples += buffer.length
    return result
  }
  window.episodePartialAudio = () => {
    if (invalid || !context || context.state !== 'running' || !segments.length ||
        !Number.isFinite(window.liveTrace?.marks.sound)) return undefined
    return { segments }
  }
})()
`
