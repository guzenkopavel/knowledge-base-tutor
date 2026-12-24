// C5 only. A synthetic microphone controlled by the browser output clock.
// This source is not connected to speakers and never reads device audio.
;(() => {
  const nativeStart = AudioBufferSourceNode.prototype.start
  const configure = async ({ pcm, offset }) => {
    const ctx = new AudioContext({ sampleRate: 48000 })
    const out = ctx.createMediaStreamDestination()
    const data = new Int16Array(Uint8Array.from(atob(pcm), (c) => c.charCodeAt(0)).buffer)
    const audio = ctx.createBuffer(1, data.length, 48000)
    const channel = audio.getChannelData(0)
    for (let i = 0; i < data.length; i++) channel[i] = data[i] / 32768
    const src = ctx.createBufferSource()
    src.buffer = audio
    src.connect(out)
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      if (!constraints.audio || constraints.video) throw Error('Audio only')
      await ctx.resume()
      return out.stream
    }
    const timer = setInterval(() => {
      const marks = window.liveTrace.marks
      const origin = offset < 0 ? marks.speak : marks.sound
      if (origin === undefined) return
      clearInterval(timer)
      const ms = Math.max(0, origin + Math.max(0, offset) - performance.now())
      nativeStart.call(src, ctx.currentTime + ms / 1000)
    }, 5)
  }
  window.configureStimulus = configure
})()
