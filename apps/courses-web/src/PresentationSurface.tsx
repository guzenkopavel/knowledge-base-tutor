import { useEffect, useRef, useState } from 'react'
import { Plot, Ruler } from './LessonSurface'
import { distancePoints, motionAt, validMotion } from './lesson-motion'
import { useVisibleParts } from './useVisibleParts'
import { lessonCapabilities } from './lesson-capabilities'

export type Address = { time?: number; interval?: number[]; event?: string }
export type Command = { type: 'take_control' | 'return_control' | 'reset' }
  | { type: 'pause'; time?: number }
  | { type: 'seek'; time: number } | { type: 'step'; direction: -1 | 1 }
  | { type: 'select'; address: Address | null } | { type: 'play'; deviceVersion: number }
  | { type: 'rate'; rate: 0.5 | 1 }
  | { type: 'device'; deviceId: string; motion: boolean }
type Mark = { id: string; kind: 'focus' | 'compare' | 'annotate'; addresses: Address[]; label?: string | null }
type Control = {
  parts: string[]; address: Address; controller: 'learner' | 'teacher'
  open: boolean; offerControl: boolean; teacherMarks: Mark[]; selection: Address | null
  comparison: Address[]; position: number; playing: boolean; startedAt: number | null
  motion: boolean; deviceVersion: number; serverTime: number; rate?: 0.5 | 1
}
type PublicData = { kind: 'motion.linear'; units: string[]; t: number[]; x: number[] }
  | { kind: 'case.events'; timeBase: string; events: { id: string; time: string; label: string }[] }
type PublicPresentation = {
  template: string; source: { id: string; revision: number; digest: string; title?: string }; mode: string; data: PublicData
  tools: Record<string, string>[]; capabilities: Record<string, string[]>
}
export type Presentation = {
  sourceTitle?: string | null
  id: string; version: string; revision: number; actionId: string
  status: 'queued' | 'shown' | 'interrupted' | 'unknown'; shownParts: string[]
  requiredParts: string[]; address: Address; control: Control; public: PublicPresentation
}
type Props = {
  presentation: Presentation
  onControl: (command: Command, revision: number) => Promise<void>
  onShown: (part: string, address: Address, revision: number) => Promise<boolean>
  onHelp?: (revision: number) => void
}
const labels: Record<string, string> = {
  ruler: 'Линейка', position: 'Координата', distance: 'Пройденный путь',
  timeline: 'История событий', before: 'Макет с миниатюрой', after: 'Нейтральный макет',
}
const number = (n: number) => Number(n.toFixed(2)).toLocaleString('ru-RU')
const same = (a: Address, b: Address) => JSON.stringify(a) === JSON.stringify(b)
const canAnimate = () => lessonCapabilities().includes('motion.time')

// Only server-projected data is shown. Controls, annotations and learner work
// have separate authorities. A visible panel reports only its actual address.
export default function PresentationSurface({ presentation: p, onControl, onShown, onHelp }: Props) {
  const root = useRef<HTMLElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [parts, setParts] = useState(p.control.parts)
  const [time, setTime] = useState(p.control.position)
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(0)
  const [motion, setMotion] = useState(canAnimate)
  const device = useRef(crypto.randomUUID())
  const playback = useRef<{ position: number; started: number; rate: number; address: string } | null>(null)
  const requestedStart = useRef<number | null>(null)
  const visibleTime = useRef(p.control.position)
  const pausePending = useRef(false)
  const [playbackRetry, retryPlayback] = useState(0)
  const [shownSelection, setShownSelection] = useState('')
  const registered = useRef(false)
  const [registeredVersion, setRegisteredVersion] = useState<number>()
  const latest = useRef({ p, onControl })
  latest.current = { p, onControl }
  const data = p.public.data
  const points = data.kind === 'motion.linear' ? data.t.map((t, i) => ({ time: t, position: data.x[i] })) : []
  const max = points.at(-1)?.time ?? 0
  const clock = p.public.tools.find(t => t.tool === 'time-control@1')
  const clockActions = clock ? p.public.capabilities[clock.id] || [] : []
  const validTemplate = data.kind === 'motion.linear'
    ? ['physics.ruler@1', 'physics.compare@1'].includes(p.public.template)
    : ['appsec.timeline@1', 'appsec.compare@1'].includes(p.public.template)
  const surfaceOpen = p.control.open || p.control.controller === 'learner'
  const enabled = p.control.controller === 'learner' && !busy
  const comparison = p.public.template === 'appsec.compare@1'
  const partLabel = (part: string) => part === 'before' && !comparison ? 'Нейтральный макет' : labels[part] || 'Часть представления'
  const selection = p.control.selection
  const selectionKey = JSON.stringify([p.id, p.revision, selection])
  const selectionPart = parts.find(part => p.control.parts.includes(part))
  const displayAddress = selection?.event ? selection : p.control.address
  const currentTime = p.control.playing ? time : p.control.address.interval?.[0] ?? p.control.position
  const eventTime = (value: string) => data.kind === 'case.events' && data.timeBase === 'sequence'
    ? 'шаг ' + Number(value) : value
  const addressLabel = (address: Address) => {
    if (address.time !== undefined) return number(address.time) + ' с'
    if (address.interval) return address.interval.map(number).join('–') + ' с'
    if (data.kind === 'case.events') {
      const event = data.events.find(e => e.id === address.event)
      if (event) return eventTime(event.time) + ' · ' + event.label
    }
    return ''
  }
  const retry = useVisibleParts(root, [p.id, p.version, p.revision, parts.join(','), p.control.open, p.control.playing].join(':'),
    async part => {
      try {
        const confirmed = await onShown(part, p.control.address, p.revision)
        if (confirmed && part.startsWith('selection:')) setShownSelection(selectionKey)
        if (!confirmed) setError('Показ не подтверждён. Проверьте квитанцию.')
        return confirmed
      } catch { setError('Показ не подтверждён. Проверьте квитанцию.'); return false }
    })
  useEffect(() => {
    playback.current = null
    requestedStart.current = null
    pausePending.current = false
    visibleTime.current = p.control.position
  }, [p.id, p.version])
  useEffect(() => {
    setParts(p.control.parts)
    if (!p.control.playing) { setTime(p.control.position); visibleTime.current = p.control.position }
    setStart(selection?.interval?.[0] ?? 0); setEnd(selection?.interval?.[1] ?? 0)
  }, [p.id, p.revision])
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const invalidate = () => {
      if (!registered.current) return
      registered.current = false
      setRegisteredVersion(undefined)
      device.current = crypto.randomUUID()
      const current = latest.current
      void current.onControl({ type: 'device', deviceId: device.current, motion: false }, current.p.revision)
        .catch(() => setError('Проверьте возможности устройства после изменения.'))
    }
    const changed = () => { setMotion(canAnimate()); invalidate() }
    query.addEventListener('change', changed)
    navigator.mediaDevices?.addEventListener('devicechange', invalidate)
    return () => {
      query.removeEventListener('change', changed)
      navigator.mediaDevices?.removeEventListener('devicechange', invalidate)
    }
  }, [])
  useEffect(() => {
    if (!p.control.playing || !surfaceOpen) {
      playback.current = null
      pausePending.current = false
      return
    }
    if (!motion || typeof requestAnimationFrame !== 'function') {
      void onControl(p.control.controller === 'learner' ? { type: 'pause', time: visibleTime.current } : { type: 'pause' }, p.revision)
        .catch(() => setError('Проверьте состояние воспроизведения.'))
      return
    }
    const rate = p.control.rate ?? 1, address = JSON.stringify(p.control.address)
    if (!playback.current || playback.current.rate !== rate || playback.current.address !== address) {
      playback.current = { position: requestedStart.current ?? p.control.position,
        started: performance.now(), rate, address }
      requestedStart.current = null
    }
    const anchor = playback.current
    let frame = 0
    const stop = (time: number) => {
      if (pausePending.current) return
      pausePending.current = true
      void onControl(p.control.controller === 'learner' ? { type: 'pause', time } : { type: 'pause' }, p.revision).catch(() => {
        pausePending.current = false
        setError('Проверьте состояние воспроизведения.')
        retryPlayback(n => n + 1)
      })
    }
    const tick = (now: number) => {
      if (pausePending.current) return
      const next = Math.min(max, anchor.position + (now - anchor.started) / 1000 * anchor.rate)
      visibleTime.current = next
      setTime(next)
      if (next < max && !document.hidden && motion) frame = requestAnimationFrame(tick)
      else stop(next)
    }
    const hidden = () => {
      if (document.hidden) {
        cancelAnimationFrame(frame)
        stop(visibleTime.current)
      }
    }
    frame = requestAnimationFrame(tick)
    document.addEventListener('visibilitychange', hidden)
    return () => { cancelAnimationFrame(frame); document.removeEventListener('visibilitychange', hidden) }
  }, [p.id, p.revision, p.control.playing, p.control.open, p.control.rate, motion, max, playbackRetry])
  async function control(command: Command) {
    if (busy) return
    setBusy(true); setError('')
    try { await onControl(command, p.revision); return true }
    catch {
      setTime(p.control.position); setParts(p.control.parts)
      setError('Управление изменилось. Проверьте актуальную версию.')
      return false
    } finally { setBusy(false) }
  }
  async function pauseVisible() {
    if (pausePending.current) return
    const frame = visibleTime.current
    pausePending.current = true
    setTime(frame)
    const ok = await control({ type: 'pause', time: frame })
    if (!ok) {
      pausePending.current = false
      playback.current = { position: frame, started: performance.now(),
        rate: p.control.rate ?? 1, address: JSON.stringify(p.control.address) }
      retryPlayback(n => n + 1)
    }
  }
  async function registerDevice() {
    const version = registered.current && registeredVersion === p.control.deviceVersion
      ? p.control.deviceVersion : p.control.deviceVersion + 1
    setBusy(true); setError('')
    try {
      await onControl({ type: 'device', deviceId: device.current, motion }, p.revision)
      registered.current = true
      setRegisteredVersion(version)
    } catch { setError('Не удалось подтвердить возможности устройства. Проверьте состояние.') }
    finally { setBusy(false) }
  }
  function supported(part: string) {
    if (!validTemplate || !p.control.open || p.control.playing) return false
    if (data.kind === 'motion.linear') return validMotion(points) &&
      ['ruler', 'position', 'distance'].includes(part) &&
      (p.control.address.time === undefined || p.control.position === p.control.address.time)
    if (part === 'timeline') return data.events.length > 0
    return ['before', 'after'].includes(part) && same(displayAddress, p.control.address) &&
      data.events.some(e => e.id === displayAddress.event)
  }
  function panel(part: string) {
    if (part === 'ruler' && data.kind === 'motion.linear' && validMotion(points)) return <div className="lc-motion">
      <Ruler points={points} position={motionAt(points, currentTime).position}/>
    </div>
    if ((part === 'position' || part === 'distance') && data.kind === 'motion.linear' && validMotion(points)) {
      const interval = selection?.interval || p.control.address.interval
      const markTimes = p.control.open ? [...new Set(p.control.teacherMarks.flatMap(m => m.addresses)
        .flatMap(a => a.time === undefined ? [] : [a.time]))] : []
      return <div className="lc-motion"><Plot points={part === 'distance' ? distancePoints(points) : points}
        view={part === 'distance' ? 'distance' : 'coordinate'} time={currentTime}
        selection={interval ? { kind: 'interval', start: interval[0], end: interval[1] } :
          selection?.time !== undefined ? { kind: 'time', time: selection.time } : null} markTimes={markTimes}
        onPick={t => { if (enabled) void control({ type: 'seek', time: t }) }}/></div>
    }
    if (data.kind === 'case.events' && part === 'timeline') return <ol>{data.events.map(e =>
      <li key={e.id} data-visible-part={p.control.open ? 'timeline' : undefined} data-visible-segment={e.id}
        aria-current={e.id === displayAddress.event ? 'true' : undefined}>
        {eventTime(e.time)} · {e.label}</li>)}</ol>
    if (data.kind === 'case.events' && (part === 'before' || part === 'after')) {
      const event = data.events.find(e => e.id === displayAddress.event)
      return <div className="lc-field" style={{ border: '1px solid #aab2c2', borderRadius: 12, padding: 12 }}>
        <small>Общий планшет · Локальный список</small>
        <div style={{ background: '#eef1f6', borderRadius: 6, padding: 10, marginTop: 8 }}>
        <div className="lc-row">
          {part === 'before' && comparison && <svg width="48" height="58" viewBox="0 0 48 58" role="img" aria-label="Миниатюра документа">
            <rect x="1" y="1" width="46" height="56" rx="3" fill="#eef0f7" stroke="#737b92"/>
            <path d="M9 14h30M9 23h30M9 32h21M9 41h25" stroke="#737b92" strokeWidth="3"/>
          </svg>}
          {part === 'after' && <span aria-label="Значок документа" style={{ fontSize: 22 }}>▤</span>}
          <div><strong>Документ 04</strong><p>Локальный файл</p></div>
        </div>
        <div style={{ borderTop: '1px solid #c7d0db', marginTop: 8, paddingTop: 6 }}>
          {event ? 'Состояние: ' + eventTime(event.time) + ' · ' + event.label : 'Событие не выбрано'}
        </div></div>
      </div>
    }
    return <p role="alert">Представление недоступно.</p>
  }
  if (!validTemplate) return <p role="alert">Представление недоступно. Показ не подтверждён.</p>
  return <section ref={root} className="lc-mastery lc-space" aria-label="Представление преподавателя">
    <h2>Учебное представление</h2>
    <p>{p.control.controller === 'learner' ? 'Управляете вы' : 'Управляет преподаватель'} ·
      {' '}{p.sourceTitle || 'Учебная опора'} · версия {p.public.source.revision}</p>
    {!p.control.open && <p>Слой преподавателя закрыт.</p>}
    {p.control.open && p.control.controller === 'teacher' && <button disabled={busy}
      onClick={() => void control({ type: 'take_control' })}>Взять управление</button>}
    {enabled && <button onClick={() => void control({ type: 'return_control' })}>Вернуть управление преподавателю</button>}
    {surfaceOpen && <div className="lc-row">{p.requiredParts.map(part => <button key={part}
      aria-pressed={parts.includes(part)} onClick={() => setParts(old => old.includes(part) ? old.filter(x => x !== part) : [...old, part])}>
      {partLabel(part)}</button>)}</div>}
    {surfaceOpen && parts.filter(part => p.control.parts.includes(part)).map(part =>
      <section key={part} data-visible-part={part !== 'timeline' && supported(part) ? part : undefined} aria-label={partLabel(part)}>
        <h3>{partLabel(part)}</h3>
        {data.kind === 'motion.linear' && p.control.address.interval &&
          <p>Интервал · {p.control.address.interval.map(number).join('–')} с</p>}
        {panel(part)}
        {selection && !p.control.playing && part === selectionPart && <div
          data-visible-part={p.control.controller === 'learner' ? 'selection:' + part : undefined} data-selected-interval>
          <p>Выбор ученика · {addressLabel(selection)}</p>
          {selection.interval && data.kind === 'motion.linear' && <svg viewBox="0 0 500 34"
            role="img" aria-label="Выбранный интервал времени">
            <path d="M35 16H460" stroke="currentColor"/>
            <rect x={35 + 425 * (selection.interval[0] - points[0].time) / (max - points[0].time)}
              y="8" width={425 * (selection.interval[1] - selection.interval[0]) / (max - points[0].time)}
              height="16" fill="#423ac7" opacity=".45"/>
            <text x="35" y="33" fontSize="12">{number(points[0].time)} с</text>
            <text x="460" y="33" textAnchor="end" fontSize="12">{number(max)} с</text>
          </svg>}
        </div>}
      </section>)}
    {selection && p.public.mode === 'training' && onHelp && <button disabled={busy || shownSelection !== selectionKey}
      onClick={() => onHelp(p.revision)}>Поделиться выбранным и задать вопрос</button>}
    {p.control.open && p.control.teacherMarks.map(mark => <p key={mark.id} data-visible-part={'mark:' + mark.id}>
      Отметка преподавателя · {mark.label || (mark.kind === 'compare' ? 'Сравнение' : 'Указатель')} ·
      {' '}{mark.addresses.map(addressLabel).join(' / ')}
    </p>)}
    {data.kind === 'case.events' && <label>Событие <select disabled={!enabled} value={selection?.event || ''}
      onChange={e => void control({ type: 'select', address: e.target.value ? { event: e.target.value } : null })}>
      <option value="">Без выбора</option>
      {data.events.map(e => <option key={e.id} value={e.id}>{eventTime(e.time)} · {e.label}</option>)}
    </select></label>}
    {data.kind === 'motion.linear' && validMotion(points) && <>
      <label>Время модели · {number(time)} с<input type="range" min={points[0].time} max={max} step="0.1" value={time}
        disabled={!enabled} onChange={e => setTime(Number(e.target.value))}
        onPointerUp={e => void control({ type: 'seek', time: Number(e.currentTarget.value) })}
        onKeyUp={e => { if (['ArrowLeft','ArrowRight','Home','End','PageUp','PageDown'].includes(e.key))
          void control({ type: 'seek', time: Number(e.currentTarget.value) }) }}/></label>
      <div className="lc-row">
        {clockActions.includes('step') && ([-1, 1] as const).map(direction =>
          <button key={direction} disabled={!enabled} onClick={() => void control({ type: 'step', direction })}>
            {direction === 1 ? 'Следующий кадр' : 'Предыдущий кадр'}</button>)}
        <button disabled={!enabled} onClick={() => void control({ type: 'reset' })}>Сбросить выбор</button>
        <button disabled={!enabled} onClick={() => void control({ type: 'select', address: { time: currentTime } })}>
          Отметить текущий момент</button>
        {selection && <button disabled={!enabled} onClick={() => void control({ type: 'select', address: null })}>
          Убрать отметку</button>}
        {clockActions.includes('play') && motion && <button disabled={!enabled || !p.control.motion ||
          registeredVersion !== p.control.deviceVersion}
          onClick={() => {
            if (p.control.playing) void pauseVisible()
            else {
              requestedStart.current = p.control.position
              visibleTime.current = p.control.position
              void control({ type: 'play', deviceVersion: p.control.deviceVersion }).then(ok => {
                if (!ok) requestedStart.current = null
              })
            }
          }}>{p.control.playing ? 'Пауза' : 'Воспроизвести'}</button>}
      </div>
      {selection?.time !== undefined && <p>Ваша отметка · {number(selection.time)} с</p>}
      {clockActions.includes('play') && <p>{motion ? 'Плавное воспроизведение поддерживается.' : 'Доступны ручные кадры.'}
        {' '}<button disabled={busy} onClick={() => void registerDevice()}>Проверить возможности устройства</button></p>}
      {clockActions.includes('play') && p.control.rate !== undefined && motion && <label>Скорость
        <select value={p.control.rate} disabled={!enabled} onChange={e =>
          void control({ type: 'rate', rate: Number(e.target.value) as 0.5 | 1 })}>
          <option value={0.5}>0,5×</option><option value={1}>1×</option>
        </select></label>}
      <fieldset disabled={!enabled}><legend>Интервал</legend>
        <label>Начало, с <input type="number" min={0} max={max} step="any" value={start} onChange={e => setStart(Number(e.target.value))}/></label>
        <label>Конец, с <input type="number" min={0} max={max} step="any" value={end} onChange={e => setEnd(Number(e.target.value))}/></label>
        <button disabled={!enabled || end <= start || end > max || start < 0}
          onClick={() => void control({ type: 'select', address: { interval: [start, end] } })}>Отметить интервал</button>
      </fieldset>
    </>}
    {error && <p role="status">{error} <button onClick={() => { setError(''); retry() }}>Сверить показ</button></p>}
  </section>
}
