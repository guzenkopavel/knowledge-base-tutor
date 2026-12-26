// 80 phases for 44100 -> 24000. Symmetric Blackman-windowed sinc at
// 10.8 kHz. Look ahead by radius samples instead of introducing leading
// silence. The start/end are zero padded only at actual phrase boundaries.
const radius = 56
const taps = Array.from({ length: 80 }, (_, phase) => {
  const row = Array.from({ length: radius * 2 + 1 }, (_, i) => {
    const x = i - radius - phase / 80
    const a = (Math.PI * x) / radius
    const omega = (2 * Math.PI * 10800) / 44100
    return Math.abs(x) > radius
      ? 0
      : (x ? Math.sin(omega * x) / x : omega) * (0.42 + 0.5 * Math.cos(a) + 0.08 * Math.cos(2 * a))
  })
  const sum = row.reduce((a, b) => a + b, 0)
  return Float64Array.from(row, (v) => v / sum)
})

import { voiceMark } from '../course-timing.ts'

export class CoursePcm {
  private rate = 0
  private tail = Buffer.alloc(0)
  private received = 0
  private produced = 0
  private pending = Buffer.alloc(0)
  private ended = false
  constructor(private emit: (pcm: Buffer, last: boolean) => Promise<void>) {}
  private convert(input: Buffer, flush = false): Buffer {
    if (this.rate === 24000) return input
    const samples = Buffer.concat([this.tail, input])
    const origin = this.received - this.tail.length / 2
    this.received += input.length / 2
    const limit = flush
      ? Math.round((this.received * 80) / 147)
      : Math.max(0, Math.ceil(((this.received - radius) * 80) / 147))
    const output = Buffer.allocUnsafe((limit - this.produced) * 2)
    for (let j = 0; this.produced < limit; this.produced++, j += 2) {
      const position = this.produced * 147
      const start = Math.floor(position / 80) - radius - origin
      const filter = taps[position % 80]
      let v = 0
      for (let k = Math.max(0, -start); k < filter.length && start + k < samples.length / 2; k++)
        v += samples.readInt16LE(2 * (start + k)) * filter[k]
      output.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(v))), j)
    }
    this.tail = Buffer.from(samples.subarray(Math.max(0, samples.length - (radius * 2 + 2) * 2)))
    return output
  }
  private async push(pcm: Buffer) {
    const data = Buffer.concat([this.pending, pcm])
    let offset = 0
    while (data.length - offset > 4800) {
      await this.emit(data.subarray(offset, offset + 4800), false)
      offset += 4800
    }
    this.pending = Buffer.from(data.subarray(offset))
  }
  async write(pcm: Buffer, rate: number) {
    if (
      this.ended ||
      ![24000, 44100].includes(rate) ||
      (this.rate && this.rate !== rate) ||
      !pcm.length ||
      pcm.length % 2 ||
      pcm.length > 1024 * 1024
    )
      throw Error('Invalid course PCM')
    this.rate = rate
    for (let offset = 0; offset < pcm.length; offset += 8192) {
      const start = performance.now()
      const normalized = this.convert(pcm.subarray(offset, offset + 8192))
      voiceMark('normalize', start, normalized.length / 2)
      await this.push(normalized)
    }
  }
  async finish() {
    if (this.ended || !this.rate) throw Error('No active PCM')
    this.ended = true
    await this.push(this.convert(Buffer.alloc(0), true))
    if (!this.pending.length) throw Error('Empty phrase')
    await this.emit(this.pending, true)
  }
}
