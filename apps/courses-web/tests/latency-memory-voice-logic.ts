export const stages = ['scene1', 'partial', 'repeat', 'other', 'scene2', 'mentor', 'resume', 'personal'] as const
export const profiles = ['L', 'G', 'X', 'F', 'L', 'L', 'L', 'L'] as const
export type Profile = typeof profiles[number]
export const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export function slotsFrom(value: string | undefined, subject: string | undefined) {
  const slots: unknown = JSON.parse(value ?? 'null')
  if (!subject || !uuid.test(subject) || !Array.isArray(slots) || slots.length !== 24 ||
      !slots.every(s => typeof s === 'string' && uuid.test(s)) ||
      new Set([...slots, subject]).size !== 25) throw Error('Invalid voice allocation')
  return slots as string[]
}
// The sealed allocation consists of six slots per voice, in G/X/F/L order.
export function voiceSlot(slots: string[], profile: Profile, used: string[]) {
  return slots.find((slot, i) => (['G','X','F','L'] as const)[Math.floor(i / 6)] === profile && !used.includes(slot))
}
export function firstExample(text: string) {
  // A deliberately narrow English sentence boundary. Ambiguous answers fail closed.
  const sentence = text.match(/(?:^|\s)([A-Z][A-Za-z ,'-]{8,115}[.!?])(?=\s|$)/)?.[1]
  if (!sentence || !/\b(weather|rain|raining|rainy|sun|sunny|wind|windy|cloud|cloudy|snow|snowing|cold|warm|hot|temperature|today|tomorrow)\b/i.test(sentence))
    throw Error('No unambiguous weather example')
  return sentence
}
export function normalize(sentence: string) {
  return sentence.toLowerCase().replace(/[^a-z ]/g, '').replace(/\s+/g, ' ').trim()
}
export type AudioFrame = { requestId:string; playbackId:string; deliveryId:string; segment:number; samples:number; rate:number }
export class Playback {
  frames: AudioFrame[] = []
  played: Record<string, number> = {}
  request?: string
  delivery?: string
  playback?: string
  invalid = false
  stopped = false
  stoppedPartial = false
  ended = false
  accept(e: Record<string, unknown>) {
    if (e.type === 'course.v2.speak') {
      if (this.request) this.invalid = true
      this.request = String(e.requestId)
      this.delivery = String(e.deliveryId)
    } else if (e.type === 'course.v2.stop') {
      if (e.requestId !== this.request) this.invalid = true
      this.stoppedPartial = this.interruptionWindow
      this.stopped = true
    } else if (e.type === 'course.v2.audioEnd') {
      if (!this.playback || e.playbackId !== this.playback || e.requestId !== this.request) this.invalid = true
      else this.ended = true
    } else if (e.type === 'course.v2.audio') {
      if (this.stopped || this.ended || !this.request || e.requestId !== this.request || e.deliveryId !== this.delivery ||
          (this.playback && e.playbackId !== this.playback) || e.segment !== this.frames.length ||
          typeof e.pcm !== 'string' || !e.pcm.length) { this.invalid = true; return }
      this.playback = String(e.playbackId)
      const samples = Buffer.from(e.pcm, 'base64').length / 2
      const rate = Number(e.sampleRate)
      if (!Number.isSafeInteger(rate) || rate < 8000 || rate > 96000 ||
          (this.frames.length && this.frames[0].rate !== rate) || !Number.isSafeInteger(samples) || samples <= 0) { this.invalid = true; return }
      this.frames.push({requestId:this.request, playbackId:this.playback, deliveryId:this.delivery!,
        segment:this.frames.length, samples, rate})
    } else if (e.type === 'course.v2.played') {
      const i = Number(e.segment), n = Number(e.playedSamples), f = this.frames[i]
      if (!f || e.playbackId !== this.playback || e.requestId !== this.request || !Number.isSafeInteger(n) ||
          this.frames.slice(0,i).some((part,j) => this.played[j] !== part.samples) ||
          n < (this.played[i] ?? 0) || n > f.samples) { this.invalid = true; return }
      this.played[i] = n
    }
  }
  get total() { return this.frames.reduce((n, f) => n + f.samples, 0) }
  get cursor() { return Object.values(this.played).reduce((n, v) => n + v, 0) }
  get partial() { return !this.invalid && this.cursor > 0 && this.cursor < this.total }
  get seconds() { return this.frames.length ? this.cursor / this.frames[0].rate : 0 }
  get bufferedSeconds() { return this.frames.length ? (this.total - this.cursor) / this.frames[0].rate : 0 }
  get interruptionWindow() {
    return !this.ended && this.partial && this.seconds >= .9 && this.seconds <= 1.2 &&
      this.bufferedSeconds > 0 && this.bufferedSeconds <= .200001
  }
  get complete() { return !this.invalid && this.ended && this.total > 0 && this.cursor === this.total }
}
export type Limit = { requests:number; microUsd:number }
export type Usage = { calls:number; spent:number }
export type Tariff = Limit & { perRequest:number }
export function admit(count:number, approved:Limit, tariff:Tariff, profile:Usage, all:Usage,
  totalLimit:number, requestLimit:number) {
  const values = [count, approved?.requests, approved?.microUsd, tariff?.requests, tariff?.microUsd,
    tariff?.perRequest, profile.calls, profile.spent, all.calls, all.spent, totalLimit, requestLimit]
  if (!values.every(v => Number.isSafeInteger(v) && v >= 0) || count < 1 || count > 3 ||
      approved.requests > 3 || approved.microUsd > 10_000_000 || totalLimit > 10_000_000) return false
  const hold = count * tariff.perRequest
  return Number.isSafeInteger(hold) && count <= approved.requests && hold <= approved.microUsd &&
    profile.calls + count <= tariff.requests && profile.spent + hold <= tariff.microUsd &&
    all.calls + count <= requestLimit && all.spent + hold <= totalLimit
}
export function matchesSnapshot(p:Playback, segments: {
  playback:string; delivery:string; segment:number; samples:number
}[]) {
  return !p.invalid && segments.length === p.frames.length && segments.length > 0 &&
    segments.every((s,i) => s.playback === p.frames[i].playbackId &&
      s.delivery === p.frames[i].deliveryId && s.segment === i && s.samples === p.frames[i].samples)
}
