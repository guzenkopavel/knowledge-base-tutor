import { useState } from 'react'
import { Plot, Ruler } from './LessonSurface'
import { distancePoints, motionAt, validMotion } from './lesson-motion'

// Only the public projection of a server-validated composition belongs here.
// The private rule and control values have no client representation.
export type PublicAssembly = {
  template: string; source: { id: string; revision: number; digest: string }; mode: 'training' | 'assessment'
  data: { kind: 'case.events'; timeBase: string; events: { id: string; time: string; label: string }[] }
    | { kind: 'motion.linear'; units: string[]; t: number[]; x: number[] }
  tools: { id: string; tool: string; state?: string; quantity?: string; input?: string; axisOf?: string }[]
  links: { from: string; to: string; type: string }[]; submission: string[]; capabilities: Record<string, string[]>
}
export type AssemblySelection = { event: string } | { start: number; end: number } | null
export type AssemblyWork = Record<string, string | { start: number; end: number }>
export type AssemblyGesture = { type: 'time'; time: number } | { type: 'event'; event: string }
  | { type: 'interval'; start: number; end: number } | { type: 'play' | 'pause' }
  | { type: 'step'; direction: -1 | 1 } | { type: 'rate'; rate: 0.5 | 1 }
  | { type: 'motion'; reduced: boolean } | { type: 'control'; owner: 'learner' | 'teacher' }
type Props = {
  assembly: PublicAssembly; time: number; selection: AssemblySelection; controller: 'learner' | 'teacher'
  playing: boolean; reducedMotion: boolean; rate: 0.5 | 1
  onGesture: (gesture: AssemblyGesture) => void
  work?: AssemblyWork; onWorkChange?: (work: AssemblyWork) => void; onSubmit?: () => void
}

const fieldNames: Record<string, string> = {
  row: 'Моя строка правила', statement: 'Моё обоснование', bounds: 'Границы интервала',
  valueWithUnit: 'Значение с единицей', expression: 'Моё выражение',
}

function AssemblyFields({ fields, selection, work, onChange, onSubmit }: {
  fields: string[]; selection: AssemblySelection; work: AssemblyWork; onChange: (work: AssemblyWork) => void; onSubmit?: () => void
}) {
  return <fieldset><legend>Моя работа</legend>
    {fields.map(field => {
      const kind = field.split('.')[1], label = fieldNames[kind] || 'Часть работы'
      const value = work[field]
      if (kind === 'bounds') return <div key={field}><p>{label} · {typeof value === 'object' ? `${value.start}–${value.end} с` : 'не заполнены'}</p>
        <button disabled={!selection || !('start' in selection)} onClick={() => {
          if (selection && 'start' in selection) onChange({ ...work, [field]: { start: selection.start, end: selection.end } })
        }}>Добавить отмеченные границы</button></div>
      return <label key={field}>{label}<textarea value={typeof value === 'string' ? value : ''}
        onChange={e => onChange({ ...work, [field]: e.target.value })}/></label>
    })}
    {onSubmit && <button disabled={fields.some(f => !work[f] || (typeof work[f] === 'string' && !(work[f] as string).trim()))}
      onClick={onSubmit}>Сдать работу</button>}
  </fieldset>
}

// The host owns the model clock and selection. Gestures never fill or submit work.
export default function LessonAssembly({ assembly: a, time, selection, controller, playing, reducedMotion, rate, onGesture,
  work, onWorkChange, onSubmit }: Props) {
  const [firstBound, setFirstBound] = useState<number>()
  const [lastBound, setLastBound] = useState<number>()
  const enabled = controller === 'learner'
  const takeControl = !enabled && <button onClick={() => onGesture({ type: 'control', owner: 'learner' })}>Взять управление</button>
  if (a.data.kind === 'case.events') {
    const events = a.data.events
    const selected = selection && 'event' in selection ? selection.event : undefined
    const views = a.tools.filter(t => t.tool === 'case-view@1')
    return <section className="lc-mastery lc-space" aria-label="Сравнение макетов">
      <h2>События А-17</h2>
      <ol>{events.map(e => <li key={e.id}><button disabled={!enabled} aria-pressed={selected === e.id}
        onClick={() => onGesture({ type: 'event', event: e.id })}>{e.time} · {e.label}</button></li>)}</ol>
      {views.map(v => {
        const event = events.find(e => e.id === selected)
        const thumbnail = v.state === 'with-thumbnail' && a.mode === 'training'
        return <section key={v.id} className="lc-motion" aria-label={thumbnail ? 'Макет с миниатюрой' : 'Нейтральный макет'}>
          <h3>{thumbnail ? 'Макет с миниатюрой' : 'Нейтральный макет'}</h3>
          <div className="lc-field" aria-label="Локальный список на планшете">
            <small>Общий планшет · Локальный список</small>
            <div className="lc-row">
              {thumbnail && <svg width="64" height="76" viewBox="0 0 64 76" role="img" aria-label="Миниатюра документа А-17">
                <rect x="1" y="1" width="62" height="74" rx="3" fill="#eef0f7" stroke="#737b92"/>
                <path d="M12 19h40M12 30h40M12 41h29M12 52h35" stroke="#737b92" strokeWidth="3"/>
              </svg>}
              <div><strong>А-17</strong><p>{event ? `Состояние на ${event.time}` : 'Событие не выбрано'}</p></div>
            </div>
            {event && <p>{event.label}</p>}
          </div>
        </section>
      })}
      {takeControl}
      {work && onWorkChange && <AssemblyFields fields={a.submission} selection={selection} work={work} onChange={onWorkChange} onSubmit={onSubmit}/>}
    </section>
  }
  const { t, x, units } = a.data
  const points = t.map((v, i) => ({ time: v, position: x[i] }))
  if (units.join(',') !== 's,m' || !validMotion(points)) return <p role="alert">Представление недоступно.</p>
  const end = t.at(-1)!, plots = a.tools.filter(tool => tool.tool === 'plot@1')
  const clock = a.tools.find(tool => tool.tool === 'time-control@1')
  const clockActions = clock ? a.capabilities[clock.id] || [] : []
  const canPlay = clockActions.includes('play')
  const interval = selection && 'start' in selection ? { kind: 'interval' as const, ...selection } : null
  function pick(value: number) {
    if (!enabled) return
    if (firstBound === undefined) setFirstBound(value)
    else if (firstBound !== value) {
      onGesture({ type: 'interval', start: Math.min(firstBound, value), end: Math.max(firstBound, value) })
      setFirstBound(undefined)
    }
  }
  return <section className="lc-mastery lc-space" aria-label="Движение по модели">
    <h2>Движение по модели</h2>
    <div className="lc-row">
      {canPlay && <button disabled={!enabled || reducedMotion} onClick={() => onGesture({ type: playing ? 'pause' : 'play' })}>
        {playing ? 'Пауза' : 'Воспроизвести'}</button>}
      <button disabled={!enabled} onClick={() => onGesture({ type: 'step', direction: -1 })}>Предыдущий кадр</button>
      <button disabled={!enabled} onClick={() => onGesture({ type: 'step', direction: 1 })}>Следующий кадр</button>
    </div>
    <label>Время модели <input type="range" min={0} max={end} step="0.1" value={time} disabled={!enabled}
      onChange={e => onGesture({ type: 'time', time: Number(e.target.value) })}/></label>
    {canPlay && <><label>Скорость <select value={rate} disabled={!enabled} onChange={e => onGesture({ type: 'rate', rate: Number(e.target.value) as 0.5 | 1 })}>
      <option value={1}>Обычная</option><option value={0.5}>Вдвое медленнее</option></select></label>
    <label><input type="checkbox" checked={reducedMotion} disabled={!enabled}
      onChange={e => onGesture({ type: 'motion', reduced: e.target.checked })}/> Без автоматического движения</label></>}
    {a.tools.some(tool => tool.tool === 'ruler@1') && <div className="lc-motion"><Ruler points={points} position={motionAt(points, time).position}/></div>}
    {plots.map(p => {
      const view = p.quantity === 'distance' ? 'distance' : 'coordinate'
      return <div key={p.id} className="lc-motion"><Plot points={view === 'distance' ? distancePoints(points) : points}
        view={view} time={time} selection={interval} onPick={pick}/></div>
    })}
    {a.tools.some(tool => tool.tool === 'interval@1') && <fieldset disabled={!enabled}><legend>Границы интервала</legend>
      <label>Первая граница, с <input type="number" min={0} max={end} step="any" value={firstBound ?? ''}
        onChange={e => setFirstBound(e.target.value === '' ? undefined : Number(e.target.value))}/></label>
      <label>Вторая граница, с <input type="number" min={0} max={end} step="any" value={lastBound ?? ''}
        onChange={e => setLastBound(e.target.value === '' ? undefined : Number(e.target.value))}/></label>
      <button disabled={firstBound === undefined || lastBound === undefined || firstBound < 0 || lastBound > end || lastBound <= firstBound}
        onClick={() => { if (firstBound !== undefined && lastBound !== undefined) {
          onGesture({ type: 'interval', start: firstBound, end: lastBound }); setFirstBound(undefined); setLastBound(undefined)
        } }}>Отметить интервал</button>
      {selection && 'start' in selection && <p>Отмечено {selection.start}–{selection.end} с</p>}
    </fieldset>}
    {takeControl}
    {work && onWorkChange && <AssemblyFields fields={a.submission} selection={selection} work={work} onChange={onWorkChange} onSubmit={onSubmit}/>}
  </section>
}
