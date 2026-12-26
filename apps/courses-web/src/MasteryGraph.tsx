import { useEffect, useRef } from 'react'

type Visual = {
  id: string
  kind: 'distance-graph' | 'coordinate-graph'
  points: { time: number; position: number }[]
  timeUnit: 's'
  positionUnit: 'm'
}

function ticks(min: number, max: number) {
  const raw = Math.max((max - min) / 6, 0.001)
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 2, 5, 10].find(n => n * power >= raw) || 10) * power
  const values: number[] = []
  for (let n = Math.ceil(min / step) * step; n <= max + step / 100 && values.length < 10; n += step)
    values.push(Math.round(n * 1000) / 1000)
  return values
}

export default function MasteryGraph({ visual, onVisible }: { visual: Visual; onVisible: () => void }) {
  const root = useRef<HTMLElement>(null)
  const report = useRef(onVisible)
  report.current = onVisible
  useEffect(() => {
    const element = root.current
    if (!element || !('IntersectionObserver' in window)) return
    const check = () => {
      const r = element.getBoundingClientRect()
      if (document.visibilityState === 'visible' && r.width && r.height &&
        r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth) report.current()
    }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.intersectionRatio >= 0.99)) check()
    }, { threshold: [0.99, 1] })
    observer.observe(element)
    const visible = () => { if (!document.hidden) { observer.unobserve(element); observer.observe(element) } }
    document.addEventListener('visibilitychange', visible)
    return () => { observer.disconnect(); document.removeEventListener('visibilitychange', visible) }
  }, [visual.id])
  const points = visual.points
  if (points.length < 2 || points.some((p, i) => !Number.isFinite(p.time) || !Number.isFinite(p.position) ||
    (i > 0 && p.time <= points[i - 1].time))) return <p role="alert">График недоступен.</p>
  const xmin = Math.min(0, ...points.map(p => p.time)), xmax = Math.max(1, ...points.map(p => p.time))
  const ymin = Math.min(0, ...points.map(p => p.position)), ymax = Math.max(1, ...points.map(p => p.position))
  const x = (v: number) => 55 + (v - xmin) * 405 / (xmax - xmin)
  const y = (v: number) => 210 - (v - ymin) * 178 / (ymax - ymin)
  const label = visual.kind === 'distance-graph' ? 'Путь' : 'Координата'
  return <figure ref={root} className="lc-motion">
    <svg viewBox="0 0 500 250" role="img" aria-label={label + ' по времени, метры и секунды'}>
      <title>{label} по времени</title>
      {ticks(xmin, xmax).map(t => <g key={'x' + t}>
        <path d={'M' + x(t) + ' 32V210'} stroke="#c7d0db" strokeWidth="1"/>
        <text x={x(t)} y="230" textAnchor="middle" fontSize="13">{t}</text>
      </g>)}
      {ticks(ymin, ymax).map(p => <g key={'y' + p}>
        <path d={'M55 ' + y(p) + 'H460'} stroke="#c7d0db" strokeWidth="1"/>
        <text x="44" y={y(p) + 5} textAnchor="end" fontSize="13">{p}</text>
      </g>)}
      <path d="M55 24V210H467" fill="none" stroke="currentColor" strokeWidth="1.5"/>
      <polyline points={points.map(p => x(p.time) + ',' + y(p.position)).join(' ')}
        stroke="#423ac7" strokeWidth="3.5" fill="none"/>
      {points.map(p => <circle key={p.time} cx={x(p.time)} cy={y(p.position)} r="4" fill="#423ac7">
        <title>{p.time} с, {p.position} м</title>
      </circle>)}
      <text x="55" y="17" fontSize="14">{label}, м</text>
      <text x="470" y="246" textAnchor="end" fontSize="14">Время, с</text>
    </svg>
    <figcaption>{label} по времени</figcaption>
  </figure>
}
