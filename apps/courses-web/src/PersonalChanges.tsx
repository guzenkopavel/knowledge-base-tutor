import { useEffect, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

type Props = { id: string; csrf: string; account: string; stateRevision: string; onApplied: () => void }
type Pending = { key: string; started: number }
const labels: Record<D['ChangeView']['status'], string> = {
  preparing: 'Готовится сравнение',
  proposed: 'Ожидает решения', accepted: 'Принято', kept: 'Оставлено без изменений',
  pending: 'Применяется', unknown: 'Требует сверки', applied: 'Применено', rejected: 'Отклонено',
}
const languageNames: Record<string, string> = { ru: 'Русский', en: 'Английский' }
function localTime(value: string) {
  const d = new Date(value)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

export default function PersonalChanges({ id, csrf, account, stateRevision, onApplied }: Props) {
  const [data, setData] = useState<D['Changes']>()
  const [version, setVersion] = useState<number>()
  const [target, setTarget] = useState('')
  const [mode, setMode] = useState<'edition' | 'order' | 'schedule' | 'languages'>('edition')
  const [order, setOrder] = useState<string[]>([])
  const [windows, setWindows] = useState<{ start: string; minutes: number }[]>([])
  const [languages, setLanguages] = useState<D['Languages']>()
  const [replacements, setReplacements] = useState<Record<string, string>>({})
  const [reason, setReason] = useState('')
  const [notice, tell] = useState('')
  const [busy, setBusy] = useState(false)
  const [blocked, block] = useState(false)
  const [missing, setMissing] = useState(false)
  const [revision, refresh] = useState(0)
  const storage = ['change-write', account, id].join(':')
  const candidate = data?.candidates?.find(c => c.id === target)
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const saved = sessionStorage.getItem(storage)
        if (saved) {
          const pending: Pending = JSON.parse(saved)
          if (live) block(true)
          try {
            const r = await learning('operation', { key: pending.key })
            if (['confirmed', 'rejected'].includes(r.state)) {
              sessionStorage.removeItem(storage)
              if (live) { block(false); setMissing(false) }
            } else if (live) {
              tell('Действие ещё проверяется. Повторная отправка заблокирована.')
              timer = setTimeout(load, 4000)
            }
          } catch (e) {
            if (live) {
              setMissing(e instanceof LearningFailure && e.status === 404)
              tell('Квитанция недоступна. Проверьте статус перед новым действием.')
            }
          }
        } else if (live) { block(false); setMissing(false) }
        const [changes, progress] = await Promise.all([
          learning('changeList', { id }), learning('progress', {}),
        ])
        if (!live) return
        setData(changes)
        setVersion(progress.courses.find(c => c.enrollmentId === id)?.version)
        if (changes.changes.some(c => ['preparing', 'accepted', 'pending'].includes(c.status)) && !timer)
          timer = setTimeout(load, 4000)
      } catch { if (live) tell('Изменения программы временно недоступны.') }
    }
    void load()
    return () => { live = false; if (timer) clearTimeout(timer) }
  }, [id, storage, revision, stateRevision])

  const goalIdentity = data?.goals?.map(g => g.id).join('\u0000')
  useEffect(() => {
    if (data) setOrder((data.goals || []).map(g => g.id))
  }, [goalIdentity])

  function selectMode(next: typeof mode) {
    setMode(next)
    if (next === 'schedule')
      setWindows((data?.context?.windows || []).map(w => ({ ...w, start: localTime(w.start) })))
    if (next === 'languages') setLanguages(data?.context?.languages || { explanation: 'ru', answer: 'ru', reading: ['ru'], audio: ['ru'] })
  }
  function move(index: number, delta: number) {
    const next = [...order], destination = index + delta
    if (destination < 0 || destination >= next.length) return
    ;[next[index], next[destination]] = [next[destination], next[index]]
    const completed = new Set<string>()
    if (next.some(id => {
      const goal = data?.goals?.find(g => g.id === id)
      const invalid = !goal || goal.prerequisites.some(p => !completed.has(p))
      completed.add(id)
      return invalid
    })) { tell('Этот порядок нарушает зависимости целей.'); return }
    tell(''); setOrder(next)
  }

  async function write(fn: (key: string) => Promise<D['Receipt']>) {
    if (busy || sessionStorage.getItem(storage)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storage, JSON.stringify({ key, started: Date.now() } satisfies Pending))
    block(true); setBusy(true); tell('')
    try {
      const r = await fn(key)
      if (['confirmed', 'rejected'].includes(r.state)) {
        sessionStorage.removeItem(storage); block(false)
      }
      tell(r.state === 'confirmed' ? 'Действие сохранено.' : 'Проверьте состояние действия.')
    } catch (e) {
      if (e instanceof LearningFailure && e.status > 0) {
        sessionStorage.removeItem(storage); block(false)
      }
      tell(e instanceof LearningFailure && e.status === 409
        ? 'Версия изменилась. Сверьте сравнение перед новым решением.'
        : 'Исход не подтверждён. Проверьте квитанцию.')
    } finally { setBusy(false); refresh(n => n + 1) }
  }
  async function propose(fn: (key: string) => Promise<D['Receipt']>) {
    if (!version || busy || blocked) return
    try {
      const latest = (await learning('progress', {})).courses.find(c => c.enrollmentId === id)?.version
      if (latest !== version) {
        setVersion(latest)
        tell('Занятие изменилось. Сверьте программу перед отправкой предложения.')
        refresh(n => n + 1)
        return
      }
      await write(fn)
    } catch { tell('Не удалось проверить актуальную версию программы.') }
  }
  async function closeMissing() {
    const saved = sessionStorage.getItem(storage)
    if (!saved) return
    const pending: Pending = JSON.parse(saved)
    if (Date.now() - pending.started < 90000) { tell('Подождите завершения исходного запроса.'); return }
    try {
      await learning('operation', { key: pending.key })
      refresh(n => n + 1)
    } catch (e) {
      if (!(e instanceof LearningFailure) || e.status !== 404) return
      try {
        await learning('changeList', { id })
        sessionStorage.removeItem(storage); block(false); setMissing(false)
        tell('Сверьте список изменений перед новым действием.')
        refresh(n => n + 1)
      } catch { tell('Не удалось сверить изменения.') }
    }
  }
  return <details className="lc-mastery" aria-label="Изменения программы">
    <summary>Изменить личную программу</summary>
    <p>Предложение сохраняется отдельно. Программа изменится только после вашего решения.</p>
    {notice && <p role="status" className="lc-alert">{notice}</p>}
    {missing && <button onClick={() => void closeMissing()}>Завершить сверку квитанции</button>}
    {data && <label>Что изменить <select value={mode} onChange={e => selectMode(e.target.value as typeof mode)}>
      <option value="edition">Редакцию программы</option>
      <option value="order">Порядок целей</option>
      <option value="schedule">Окна занятий</option>
      <option value="languages">Языки</option>
    </select></label>}
    {data && mode !== 'edition' && <form onSubmit={e => {
      e.preventDefault()
      if (!version || !reason.trim()) return
      try {
        const nextWindows = mode === 'schedule'
          ? windows.map(w => ({ start: new Date(w.start).toISOString(), minutes: w.minutes })) : null
        void propose(key => learning('changePropose', { id }, {
          targetEditionId: null, reason, order: mode === 'order' ? order : null,
          removeGoals: [], addVisualGoals: [], replacements: {},
          windows: nextWindows, languages: mode === 'languages' ? languages || null : null,
        }, { csrf, version, key }))
      } catch { tell('Проверьте даты и продолжительность занятий.') }
    }}>
      {mode === 'order' && <ol>{order.map((goal, index) => <li key={goal}>
        {data.goals?.find(g => g.id === goal)?.title}
        <button type="button" disabled={!index} aria-label={'Выше · ' + data.goals?.find(g => g.id === goal)?.title}
          onClick={() => move(index, -1)}>Выше</button>
        <button type="button" disabled={index === order.length - 1} aria-label={'Ниже · ' + data.goals?.find(g => g.id === goal)?.title}
          onClick={() => move(index, 1)}>Ниже</button>
      </li>)}</ol>}
      {mode === 'schedule' && <>
        {windows.map((w, i) => <fieldset key={i}><legend>Занятие {i + 1}</legend>
          <label>Начало <input required type="datetime-local" value={w.start} onChange={e =>
            setWindows(old => old.map((x, j) => j === i ? { ...x, start: e.target.value } : x))}/></label>
          <label>Минуты <input required type="number" min={1} value={w.minutes} onChange={e =>
            setWindows(old => old.map((x, j) => j === i ? { ...x, minutes: Number(e.target.value) } : x))}/></label>
          <button type="button" disabled={windows.length <= 1} onClick={() => setWindows(old => old.filter((_, j) => j !== i))}>Убрать окно</button>
        </fieldset>)}
        <button type="button" onClick={() => setWindows(old => [...old, { start: '', minutes: 30 }])}>Добавить окно</button>
      </>}
      {mode === 'languages' && languages && <>
        {(['explanation', 'answer'] as const).map((field, i) => <label key={field}>{i ? 'Язык ответа' : 'Язык объяснений'}
          <select value={languages[field]} onChange={e => setLanguages({ ...languages, [field]: e.target.value })}>
            {Object.entries(languageNames).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select></label>)}
        {(['reading', 'audio'] as const).map(field => <fieldset key={field}><legend>{field === 'reading' ? 'Языки чтения' : 'Языки аудио'}</legend>
          {Object.entries(languageNames).map(([code, name]) => <label key={code}><input type="checkbox"
            checked={languages[field].includes(code)} onChange={e => setLanguages({ ...languages,
              [field]: e.target.checked ? [...languages[field], code] : languages[field].filter(x => x !== code),
            })}/>{name}</label>)}
        </fieldset>)}
      </>}
      <label>Причина <textarea required value={reason} onChange={e => setReason(e.target.value)}/></label>
      <button disabled={busy || blocked || !version || (mode === 'order' && !order.length) ||
        (mode === 'schedule' && !windows.length) || (mode === 'languages' && !languages)}>Подготовить сравнение</button>
    </form>}
    {data && mode === 'edition' && (data.candidates?.length ? <form onSubmit={e => {
      e.preventDefault()
      if (!version || !candidate || !reason.trim()) return
      void propose(key => learning('changePropose', { id }, {
        targetEditionId: target, reason, order: null, removeGoals: (candidate.removedGoals || []).map(g => g.id), addVisualGoals: [],
        replacements: Object.fromEntries(Object.entries(replacements).filter(([, value]) => value !== 'none')),
        windows: null, languages: null,
      }, { csrf, version, key }))
    }}>
      <label>Редакция программы <select required value={target} onChange={e => { setTarget(e.target.value); setReplacements({}) }}>
        <option value="">Выберите редакцию</option>
        {data.candidates.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
      </select></label>
      {candidate?.removedGoals?.map(g => <label key={g.id}>Замена цели «{g.title}»
        <select required value={replacements[g.id] ?? 'unselected'} onChange={e => setReplacements(old => ({
          ...old, [g.id]: e.target.value,
        }))}>
          <option value="unselected" disabled>Выберите действие</option>
          <option value="none">Убрать без замены</option>
          {candidate.addedGoals?.map(a => <option key={a.id} value={a.id}>{a.title}</option>)}
        </select>
      </label>)}
      {!!candidate?.addedGoals?.length && <p>Новые цели · {candidate.addedGoals.map(g => g.title).join(', ')}</p>}
      <label>Причина <textarea required value={reason} onChange={e => setReason(e.target.value)}/></label>
      <button disabled={busy || blocked || !version}>Подготовить сравнение</button>
    </form> : <p>Доступных альтернативных редакций нет.</p>)}
    {data?.changes.map(c => <section key={c.id} className="lc-prompt">
      <strong>Предложение · версия {c.version} · {labels[c.status]}</strong>
      <p>{c.reason}</p>
      {([['До изменения', c.before], ['После изменения', c.after],
        ['Сохранится', c.preserved], ['Останется проверить', c.remaining]] as const).map(([title, rows]) =>
        <details key={title}><summary>{title}</summary><ul>{rows.map((r, i) => <li key={i}>{r}</li>)}</ul></details>)}
      {c.needsReconciliation && <p role="status">Занятие изменилось. Подготовьте новое сравнение перед решением.</p>}
      {(c.status === 'proposed' || c.needsReconciliation) && <>
        {c.policy === 'fixed' && <p>Обязательные результаты фиксированной программы сохраняются.</p>}
        <button disabled={busy || blocked} onClick={() => void write(key => learning('changeDecide', { id, changeId: c.id },
          { decision: 'keep', digest: c.digest }, { csrf, version: c.version, key }))}>Оставить текущую программу</button>
        {c.needsReconciliation
          ? <button disabled={busy || blocked} onClick={() => void write(key => learning('changeDecide', { id, changeId: c.id },
            { decision: 'reconcile', digest: c.digest }, { csrf, version: c.version, key }))}>Подготовить актуальное сравнение</button>
          : <button disabled={busy || blocked || (c.policy === 'fixed' && c.outcomesChanged)} onClick={() => void write(key => learning('changeDecide', { id, changeId: c.id },
            { decision: 'accept', digest: c.digest }, { csrf, version: c.version, key }))}>Согласиться с изменением</button>}
      </>}
      {c.status === 'applied' && <button onClick={onApplied}>Обновить занятие</button>}
    </section>)}
    <button onClick={() => refresh(n => n + 1)}>Проверить изменения</button>
  </details>
}
