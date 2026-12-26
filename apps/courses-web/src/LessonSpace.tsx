import { useEffect, useRef, useState, type ReactNode } from 'react'
import { distancePoints, motionAt, validMotion, type Point } from './lesson-motion'
import { Plot, Ruler } from './LessonSurface'

export type SpaceView = 'text' | 'ruler' | 'coordinate' | 'distance'
export type SpaceSelection =
  | { kind: 'row'; rowId: string }
  | { kind: 'interval'; start: number; end: number }
  | { kind: 'time'; time: number }
export type SpaceOperation =
  | { type: 'seek'; time: number }
  | { type: 'step'; direction: -1 | 1 }
  | { type: 'view'; view: 'coordinate' | 'distance' }
  | { type: 'select'; selection: SpaceSelection | null }
  | { type: 'control'; owner: 'learner' | 'teacher' }
  | { type: 'rate'; rate: 0.5 | 1 }
  | { type: 'motion'; reduced: boolean }
  | { type: 'play' | 'pause' }
export type SpaceOrigin = { source: 'voice_transcript' | 'edited_transcript'; transcriptId: string }
export type SpaceWork = { entries: Record<string, string>; selections: SpaceSelection[]; provenance?: Record<string, SpaceOrigin> }
export type SpaceState = {
  id: string; revision: number; resourceId: string; resourceVersion: string
  kind: 'text' | 'ruler' | 'graph'; view: SpaceView; position: number | null
  selection: SpaceSelection | null; controller: 'learner' | 'teacher'
  workRevision: number; work: SpaceWork; playing: boolean; rate: 0.5 | 1; reducedMotion: boolean
  resource: {
    id: string; version: string; kind: 'text' | 'ruler' | 'graph'
    rows?: { id: string; text: string }[]; points?: Point[]; views?: SpaceView[]
  }
}
type Props = {
  state: SpaceState
  canSubmit: boolean
  fields?: { id: string; label: string }[]
  renderVoice?: (fieldId: string, accept: (text: string, origin: SpaceOrigin) => void) => ReactNode
  onOperation: (op: SpaceOperation, revision: number) => Promise<void>
  onVisible: (view: SpaceView, revision: number, rowIds: string[], position: number | null, selection: SpaceSelection | null) => void
  onSave: (work: SpaceWork, workRevision: number) => Promise<void>
  onSubmit: (workRevision: number) => Promise<void>
  onHelp: () => void
}
const viewName: Record<SpaceView, string> = {
  text: 'Строки', ruler: 'Линейка', coordinate: 'Координата', distance: 'Пройденный путь',
}
const number = (n: number) => Number(n.toFixed(2)).toLocaleString('ru-RU')

// One model clock drives every view. Controls never write into the learner's work.
export default function LessonSpace({ state: s, fields = [], renderVoice, canSubmit, onOperation, onVisible, onSave, onSubmit, onHelp }: Props) {
  const [time, setTime] = useState(s.position || 0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [work, setWork] = useState<SpaceWork>(s.work)
  const [start, setStart] = useState(s.resource.points?.[0]?.time || 0)
  const [end, setEnd] = useState(s.resource.points?.at(-1)?.time || 0)
  const [dirty, setDirty] = useState(false)
  const [voiceField, setVoiceField] = useState(fields[0]?.id || '')
  const [selectStart, setSelectStart] = useState<number>()
  const root = useRef<HTMLElement>(null)
  const reported = useRef(new Set<string>())
  const live = useRef({ onVisible, onOperation, state: s })
  live.current = { onVisible, onOperation, state: s }
  const points = s.resource.points || []
  const valid = validMotion(points)
  const first = points[0]?.time || 0, last = points.at(-1)?.time || 0
  const position = motionAt(points, time)
  const enabled = s.controller === 'learner' && !busy

  useEffect(() => {
    setTime(s.position || 0)
    setSelectStart(undefined)
    if (!s.playing || s.reducedMotion || document.hidden) return
    const startTime = performance.now(), origin = s.position || 0
    let frame = 0
    const tick = (now: number) => {
      const t = Math.min(last, origin + Math.max(0, now - startTime) / 1000 * s.rate)
      setTime(t)
      if (t < last) frame = requestAnimationFrame(tick)
      else void live.current.onOperation({ type: 'pause' }, live.current.state.revision).catch(() => {})
    }
    frame = requestAnimationFrame(tick)
    const hidden = () => {
      if (document.hidden) {
        cancelAnimationFrame(frame)
        void live.current.onOperation({ type: 'pause' }, live.current.state.revision).catch(() => {})
      }
    }
    document.addEventListener('visibilitychange', hidden)
    return () => { cancelAnimationFrame(frame); document.removeEventListener('visibilitychange', hidden) }
  }, [s.id, s.revision, s.position, s.playing, s.rate, s.reducedMotion, last])
  useEffect(() => {
    setWork(s.work); setDirty(false)
  }, [s.id, s.workRevision])
  useEffect(() => {
    const el = root.current
    if (!el || !('IntersectionObserver' in window)) return
    const check = (target: HTMLElement) => {
      const r = target.getBoundingClientRect(), view = target.dataset.spaceView as SpaceView
      const rowId = target.dataset.rowId
      const marker = [s.id, s.revision, view, rowId].join(':')
      if (!document.hidden && view && r.width && r.height && r.top >= 0 && r.left >= 0 &&
        r.bottom <= innerHeight && r.right <= innerWidth && !reported.current.has(marker)) {
        reported.current.add(marker)
        live.current.onVisible(view, s.revision, rowId ? [rowId] : [], s.position, s.selection)
      }
    }
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.intersectionRatio >= 0.99) check(entry.target as HTMLElement)
    }, { threshold: [0.99, 1] })
    const elements = [...el.querySelectorAll<HTMLElement>('[data-space-view]')]
    elements.forEach(e => observer.observe(e))
    const visible = () => { if (!document.hidden) elements.forEach(e => { observer.unobserve(e); observer.observe(e) }) }
    document.addEventListener('visibilitychange', visible)
    return () => { observer.disconnect(); document.removeEventListener('visibilitychange', visible) }
  }, [s.id, s.revision, s.view, s.resource.id, s.resource.version])

  async function run(op: SpaceOperation) {
    if (busy) return
    setBusy(true); setError('')
    try { await onOperation(op, s.revision) }
    catch { setError('Изменение не подтверждено. Проверьте состояние занятия.') }
    finally { setBusy(false) }
  }
  async function save() {
    setBusy(true); setError('')
    try { await onSave(work, s.workRevision); setDirty(false) }
    catch { setError('Черновик не сохранён. Проверьте версию работы.') }
    finally { setBusy(false) }
  }
  async function submit() {
    setBusy(true); setError('')
    try { await onSubmit(s.workRevision) }
    catch { setError('Сдача не подтверждена. Проверьте квитанцию.') }
    finally { setBusy(false) }
  }
  function select(selection: SpaceSelection) {
    void run({ type: 'select', selection })
  }
  function addSelection() {
    if (!s.selection) return
    setWork(old => ({ ...old, selections: [...old.selections, s.selection!] })); setDirty(true)
  }
  function selectionLabel(sel: SpaceSelection) {
    if (sel.kind === 'row') return s.resource.rows?.find(r => r.id === sel.rowId)?.text || 'Строка'
    if (sel.kind === 'time') return number(sel.time) + ' с'
    return number(sel.start) + '–' + number(sel.end) + ' с · ' + viewName[s.view]
  }
  return <section ref={root} className="lc-mastery lc-space" aria-label="Учебное поле">
    <h2>Общее учебное поле</h2>
    <p>Версия материала {s.resourceVersion} · {s.controller === 'learner' ? 'Управляете вы' : 'Управляет преподаватель'}</p>
    {(s.resource.views?.length || 0) > 1 && <div className="lc-row" aria-label="Вид графика">
      {(s.resource.views || []).filter((v): v is 'coordinate' | 'distance' => v === 'coordinate' || v === 'distance')
        .map(v => <button key={v} aria-pressed={s.view === v} disabled={!enabled} onClick={() => void run({ type: 'view', view: v })}>{viewName[v]}</button>)}
    </div>}
    {s.kind === 'text' && <ol>
      {s.resource.rows?.map(row => <li key={row.id} data-space-view="text" data-row-id={row.id}>
        <button type="button" disabled={!enabled} aria-pressed={s.selection?.kind === 'row' && s.selection.rowId === row.id}
          onClick={() => select({ kind: 'row', rowId: row.id })}>{row.text}</button>
      </li>)}
    </ol>}
    {s.kind !== 'text' && valid && <>
      <div className="lc-row">
        <button disabled={!enabled || s.reducedMotion} onClick={() => void run({ type: s.playing ? 'pause' : 'play' })}>
          {s.playing ? 'Пауза' : 'Воспроизвести'}</button>
        <button disabled={!enabled} onClick={() => void run({ type: 'step', direction: -1 })}>Предыдущий кадр</button>
        <button disabled={!enabled} onClick={() => void run({ type: 'step', direction: 1 })}>Следующий кадр</button>
      </div>
      <label>Время модели · {number(time)} с
        <input type="range" min={first} max={last} step="0.1" value={time} disabled={!enabled}
          onChange={e => setTime(Number(e.target.value))}
          onPointerUp={e => void run({ type: 'seek', time: Number(e.currentTarget.value) })}
          onKeyUp={e => { if (['ArrowLeft','ArrowRight','Home','End','PageUp','PageDown'].includes(e.key))
            void run({ type: 'seek', time: Number(e.currentTarget.value) }) }}/>
      </label>
      <label>Скорость <select value={s.rate} disabled={!enabled} onChange={e => void run({ type: 'rate', rate: Number(e.target.value) as 0.5 | 1 })}>
        <option value={1}>Обычная</option><option value={0.5}>Вдвое медленнее</option>
      </select></label>
      <label><input type="checkbox" checked={s.reducedMotion} disabled={!enabled}
        onChange={e => void run({ type: 'motion', reduced: e.target.checked })}/> Без автоматического движения</label>
      {s.kind === 'ruler' && <div data-space-view="ruler" className="lc-motion">
        <Ruler points={points} position={position.position}/>
      </div>}
      {s.kind === 'graph' && (s.resource.views || []).filter((v): v is 'coordinate' | 'distance' =>
        v === s.view && (v === 'coordinate' || v === 'distance')).map(v =>
        <div key={v} data-space-view={v} className="lc-motion">
          <Plot points={v === 'distance' ? distancePoints(points) : points} view={v} time={time}
            selection={s.selection} onPick={t => {
              if (!enabled) return
              if (selectStart === undefined) { setSelectStart(t); setError('Выберите вторую границу участка.') }
              else { select({ kind: 'interval', start: Math.min(selectStart, t), end: Math.max(selectStart, t) }); setSelectStart(undefined); setError('') }
            }}/>
        </div>)}
      <fieldset><legend>Моя отметка</legend>
        <label>Начало, с <input type="number" min={first} max={last} step="any" value={start}
          onChange={e => setStart(Number(e.target.value))}/></label>
        <label>Конец, с <input type="number" min={first} max={last} step="any" value={end}
          onChange={e => setEnd(Number(e.target.value))}/></label>
        <button disabled={!enabled || start < first || end > last || end <= start}
          onClick={() => select({ kind: 'interval', start, end })}>Отметить интервал</button>
        <button disabled={!enabled} onClick={() => select({ kind: 'time', time })}>Отметить момент</button>
      </fieldset>
    </>}
    {s.kind !== 'text' && !valid && <p role="alert">Представление недоступно.</p>}
    {s.controller === 'teacher' && <button disabled={busy} onClick={() => void run({ type: 'control', owner: 'learner' })}>Взять управление</button>}
    {s.selection && <p>Моя отметка · {selectionLabel(s.selection)}</p>}
    <button disabled={!s.selection || busy} onClick={onHelp}>Спросить об отметке</button>
    <fieldset><legend>Моя работа</legend>
      <button disabled={!s.selection || busy} onClick={addSelection}>Добавить отметку в работу</button>
      {work.selections.map((sel, i) => <p key={i}>{selectionLabel(sel)} <button onClick={() => {
        setWork(old => ({ ...old, selections: old.selections.filter((_, j) => j !== i) })); setDirty(true)
      }}>Убрать</button></p>)}
      {fields.map(f => <label key={f.id}>{f.label}<textarea value={work.entries[f.id] || ''} onFocus={() => setVoiceField(f.id)} onChange={e => {
        const value = e.target.value
        setWork(old => {
          const provenance = { ...old.provenance }
          if (!value) delete provenance[f.id]
          else if (provenance[f.id]) provenance[f.id] = { ...provenance[f.id], source: 'edited_transcript' }
          return { ...old, entries: { ...old.entries, [f.id]: value }, provenance }
        }); setDirty(true)
      }}/></label>)}
      {renderVoice && fields.length > 0 && <>
        <label>Часть работы для диктовки <select value={voiceField} onChange={e => setVoiceField(e.target.value)}>
          {fields.map(f => <option key={f.id} value={f.id}>{f.label}</option>)}
        </select></label>
        {renderVoice(voiceField, (text, origin) => {
          if (!fields.some(f => f.id === voiceField)) return
          setWork(old => ({ ...old, entries: { ...old.entries, [voiceField]: text },
            provenance: { ...old.provenance, [voiceField]: origin } })); setDirty(true)
        })}
      </>}
      <button disabled={!dirty || busy} onClick={() => void save()}>Сохранить работу</button>
      {canSubmit && <button disabled={dirty || busy || !s.workRevision} onClick={() => void submit()}>Сдать сохранённую работу</button>}
    </fieldset>
    {error && <p role="status">{error}</p>}
  </section>
}
