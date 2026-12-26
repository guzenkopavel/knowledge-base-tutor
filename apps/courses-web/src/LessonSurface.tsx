import { type Point } from './lesson-motion'
import { type SpaceSelection } from './LessonSpace'

const number = (n: number) => Number(n.toFixed(2)).toLocaleString('ru-RU')

// Use readable model units even when the source duration is not divisible
// into a fixed number of grid cells.
function ticks(min: number, max: number) {
  const raw = (max - min) / 8
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 2, 5, 10].find(n => n * power >= raw) || 10) * power
  const values: number[] = []
  for (let n = Math.ceil(min / step) * step; n <= max + step / 100 && values.length < 12; n += step)
    values.push(Number(n.toPrecision(12)))
  return values
}

export function Ruler({ points, position }: { points: Point[]; position: number }) {
  const min = Math.min(0, ...points.map(p => p.position)), max = Math.max(1, ...points.map(p => p.position))
  const x = (v: number) => 35 + (v - min) * 425 / (max - min)
  return <svg viewBox="0 0 500 100" role="img" aria-label="Линейка положения в метрах">
    <path d="M35 58H460" stroke="currentColor"/>
    {Array.from({ length: 6 }, (_, i) => min + (max - min) * i / 5).map(v => <g key={v}>
      <path d={`M${x(v)} 50v16`} stroke="currentColor"/><text x={x(v)} y="85" textAnchor="middle" fontSize="13">{number(v)}</text>
    </g>)}
    <circle cx={x(position)} cy="36" r="10" fill="#423ac7"/><text x="475" y="85">м</text>
  </svg>
}

export function Plot({ points, view, time, selection, onPick, markTimes = [] }: {
  points: Point[]; view: 'coordinate' | 'distance'; time: number; selection: SpaceSelection | null; onPick: (t: number) => void
  markTimes?: number[]
}) {
  const minT = points[0].time, maxT = points.at(-1)!.time
  const min = Math.min(0, ...points.map(p => p.position)), max = Math.max(1, ...points.map(p => p.position))
  const x = (v: number) => 48 + (v - minT) * 412 / (maxT - minT)
  const y = (v: number) => 200 - (v - min) * 170 / (max - min)
  const name = view === 'coordinate' ? 'Координата' : 'Пройденный путь'
  return <svg viewBox="0 0 500 245" role="img" aria-label={name + ' по времени'} onClick={e => {
    const matrix = e.currentTarget.getScreenCTM()
    if (!matrix) return
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse())
    if (p.x >= 48 && p.x <= 460) onPick(Math.round((minT + (p.x - 48) * (maxT - minT) / 412) * 10) / 10)
  }}>
    <text x="48" y="18" fontSize="14">{name}, м</text>
    {selection?.kind === 'interval' && <rect x={x(selection.start)} y="30"
      width={Math.max(0, x(selection.end) - x(selection.start))} height="170" fill="#423ac7" opacity=".13"/>}
    {selection?.kind === 'time' && <path d={`M${x(selection.time)} 30V200`} stroke="#423ac7" strokeWidth="3"/>}
    {markTimes.map(t => <path key={t} d={`M${x(t)} 30V200`} stroke="#397048" strokeWidth="3" strokeDasharray="3 3"/>)}
    {ticks(minT, maxT).map(t => <g key={t} data-time-tick={t}>
      <path d={`M${x(t)} 30V200`} stroke="#c7d0db"/><text x={x(t)} y="220" textAnchor="middle" fontSize="13">{number(t)}</text>
    </g>)}
    {ticks(min, max).map(v => <g key={v} data-value-tick={v}>
      <path d={`M48 ${y(v)}H460`} stroke="#c7d0db"/><text x="40" y={y(v) + 4} textAnchor="end" fontSize="13">{number(v)}</text>
    </g>)}
    <path d="M48 30V200H460" fill="none" stroke="currentColor"/>
    <polyline points={points.map(p => x(p.time) + ',' + y(p.position)).join(' ')} fill="none" stroke="#423ac7" strokeWidth="3"/>
    <path data-time-cursor="true" d={`M${x(time)} 30V200`} stroke="#a34c0a" strokeWidth="2" strokeDasharray="5 4"/>
    <text x="460" y="240" textAnchor="end" fontSize="14">Время, с</text>
  </svg>
}
