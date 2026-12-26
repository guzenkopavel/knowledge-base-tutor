// Reject ambiguous metadata before any bytes reach the player. Some routes
// contractually fix the rate, others must declare it in each response.
export function monoPcmRate(header: string | null, defaultRate?: number): number {
  const [media, ...params] = (header ?? '').split(';')
  if (media.trim().toLowerCase() !== 'audio/pcm') return NaN
  const seen = new Set<string>()
  let rate = defaultRate
  for (const param of params) {
    const name = param.split('=', 1)[0].trim().toLowerCase()
    if (name !== 'rate' && name !== 'channels') continue
    const match = /^\s*(?:rate|channels)\s*=\s*(?:"([0-9]+)"|([0-9]+))\s*$/i.exec(param)
    if (!match || seen.has(name)) return NaN
    seen.add(name)
    const value = Number(match[1] ?? match[2])
    if (name === 'rate') rate = value
    else if (value !== 1) return NaN
  }
  return rate ?? NaN
}
