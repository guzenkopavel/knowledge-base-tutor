import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'
import TutorText from './TutorText'
import CourseVoice from './CourseVoice'
import IntentReadiness from './IntentReadiness'

type Input = D['IntentInput']
type Pending = { key: string; kind: 'create' | 'turn' | 'preview' | 'select'; started: number }
type Props = {
  course: string
  edition: string
  teacher: string
  csrf: string
  account: string
  onOpen: (id: string) => void
  onGeneral: () => void
  onClose: () => void
}
const capabilities = ['appsec.v1', 'motion.v1', 'text', 'graph', 'ruler', 'table', 'distance-graph', 'mastery.v1']
const defaultGoals: Record<string, string> = {
  'physics-intro': 'Научиться находить остановку и полный путь по линейке',
  'physics-9': 'Объяснить движение и возвращение по графику координаты',
  'science-ks3': 'Научиться читать график движения',
  'physics-9-flex': 'Объяснить движение и возвращение по графику координаты',
  'mobile-appsec': 'Подготовить требования для общего планшета при смене сотрудников',
  'mobile-appsec-flex': 'Подготовить требования для общего планшета при смене сотрудников',
}
const comparisonLabels: Record<string, string> = {
  origin: 'Основа программы', sourceEditionId: 'Исходная редакция', profile: 'Учебный профиль',
  school: 'Школьная программа', languages: 'Языки', preparation: 'Исходная подготовка',
  context: 'Применение знаний', presentation: 'Подача', sessionsPerWeek: 'Число занятий',
  weeklyMinutes: 'Недельная нагрузка', windows: 'Окна занятий', deadline: 'Срок',
}
function comparisonText(value: string) {
  const key = value.match(/^Изменено — (\w+)$/)?.[1]
  return key ? 'Изменено · ' + (comparisonLabels[key] || 'Параметры программы') : value
}
const localDate = (offset: number) => {
  const d = new Date(Date.now() + offset * 86400000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
const languages: Record<string, string> = { ru: 'Русский', en: 'Английский' }
const languageName = (code: string) => languages[code] || code
const sentence = (s: string) => s.replace(/[.!?]+;\s*/g, '; ').replace(/[.;]+$/g, '')
const sourceName = (s: string) => /^Условие · [A-Za-z0-9_-]+$/.test(s) ? 'Условие упражнения' : s
function lessons(count: number) {
  const form = new Intl.PluralRules('ru-RU').select(count)
  return count + ' ' + (form === 'one' ? 'занятие' : form === 'few' ? 'занятия' : 'занятий')
}
function setLink(course: string, intent: string, preview = '') {
  const url = new URL(location.href)
  url.searchParams.set('course', course)
  if (intent) url.searchParams.set('intent', intent)
  else url.searchParams.delete('intent')
  if (preview) url.searchParams.set('intentPreview', preview)
  else url.searchParams.delete('intentPreview')
  history.replaceState(null, '', url)
}

export default function IntentWorkspace({ course, edition, teacher, csrf, account, onOpen, onGeneral, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [id, setId] = useState(() => new URLSearchParams(location.search).get('intent') || '')
  const [previewId, setPreviewId] = useState(() => new URLSearchParams(location.search).get('intentPreview') || '')
  const [view, setView] = useState<D['IntentView']>()
  const [preview, setPreview] = useState<D['IntentPreview']>()
  const [selection, setSelection] = useState<D['SelectionView']>()
  const [school, setSchool] = useState<D['SchoolOptions']>()
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  const [editing, edit] = useState(false)
  const [confirmedVersion, confirmVersion] = useState<number>()
  const [carryover, setCarryover] = useState(false)
  const [revision, refresh] = useState(0)
  const [unresolved, setUnresolved] = useState(false)
  const [missing, setMissing] = useState(false)
  const pendingKey = ['intent-write', account, course, id || 'new'].join(':')
  const [kind, setKind] = useState<'request' | 'template' | 'import'>('request')
  const [approvedAssessment, setApprovedAssessment] = useState(false)
  const [goal, setGoal] = useState(defaultGoals[course] || '')
  const [platform, setPlatform] = useState('mobile')
  const [deadline, setDeadline] = useState(() => localDate(3))
  const [windows, setWindows] = useState(() => [
    { start: localDate(1), minutes: 30 }, { start: localDate(2), minutes: 30 },
  ])
  const [readingEn, setReadingEn] = useState(false)
  const [audioEn, setAudioEn] = useState(false)
  const [answer, setAnswer] = useState('ru')
  const [explanation, setExplanation] = useState('ru')
  const [preparation, setPreparation] = useState('')
  const [context, setContext] = useState('')
  const [presentation, setPresentation] = useState('')
  const [territory, setTerritory] = useState('')
  const [year, setYear] = useState('')
  const [subject, setSubject] = useState('')
  const [schoolChoice, setSchoolChoice] = useState('')
  const [message, setMessage] = useState('')
  const [voiceDraft, setVoiceDraft] = useState<{ id: string; text: string; uncertain: boolean }>()
  useEffect(() => { setCarryover(false) }, [previewId])
  const minutes = windows.reduce((sum, w) => sum + w.minutes, 0)
  const sessions = windows.length

  useEffect(() => {
    const box = dialog.current
    box?.showModal()
    setLink(course, id, previewId)
    return () => box?.close()
  }, [])
  useEffect(() => {
    let live = true
    async function read() {
      try {
        const stored = sessionStorage.getItem(pendingKey)
        if (stored) {
          const pending: Pending = JSON.parse(stored)
          setUnresolved(true)
          let receipt: D['Receipt'] | undefined
          try {
            receipt = await learning('operation', { key: pending.key })
          } catch (error) {
            if (live && error instanceof LearningFailure && error.status === 404) {
              setMissing(true)
              tell('Квитанция не найдена. Проверьте состояние перед завершением ожидания.')
            } else if (live) tell('Исход действия пока недоступен. Проверьте статус повторно.')
          }
          if (!live) return
          if (receipt) setMissing(false)
          if (receipt && ['confirmed', 'rejected'].includes(receipt.state)) {
            sessionStorage.removeItem(pendingKey)
            setUnresolved(false); setMissing(false)
            if (receipt.state === 'rejected') tell('Действие отклонено. Сверьте актуальную версию.')
            if (receipt.state === 'confirmed' && receipt.resourceId) {
              if (pending.kind === 'create') {
                setId(receipt.resourceId); setLink(course, receipt.resourceId)
                return
              }
              if (pending.kind === 'preview') {
                setPreviewId(receipt.resourceId); setLink(course, id, receipt.resourceId)
                return
              }
            }
            if (pending.kind === 'turn') {
                setMessage(''); setVoiceDraft(undefined); edit(false); confirmVersion(undefined); setPreviewId(''); setLink(course, id)
            }
          } else if (receipt) {
            tell('Действие обрабатывается. Повторная отправка заблокирована.')
          }
        } else if (live) { setUnresolved(false); setMissing(false) }
        if (!id) return
        const [next, chosen] = await Promise.all([
          learning('intentView', { id }), learning('intentSelection', { id }),
        ])
        if (!live) return
        setView(next)
        setSelection(chosen)
        if (previewId) {
          const p = await learning('intentPreviewView', { id, previewId })
          if (live) setPreview(p)
        } else setPreview(undefined)
      } catch {
        if (live) tell('Не удалось сверить состояние замысла. Проверьте доступ и обновите статус.')
      }
    }
    void read()
    return () => { live = false }
  }, [id, previewId, revision, pendingKey, course])

  // Poll only states reported as in progress. No write is repeated by polling.
  useEffect(() => {
    if ((!unresolved || missing) && view?.status !== 'pending' && preview?.status !== 'pending' &&
      !preview?.readiness?.blocks.some(b => b.status === 'pending') &&
      !['queued', 'preparing', 'unknown'].includes(selection?.status || '')) return
    const timer = setInterval(() => refresh(n => n + 1), 4000)
    return () => clearInterval(timer)
  }, [unresolved, missing, view?.status, preview?.status, preview?.readiness, selection?.status])

  function input(): Input {
    const option = school?.options.find(o => o.curriculum.id === schoolChoice)
    const sourceEditionId = option?.sourceEditionId || edition
    const origin: Input['origin'] = kind === 'template' ? { kind, editionId: sourceEditionId }
      : kind === 'import' ? { kind, sourceId: 'field-science', revision: 1, useApprovedAssessment: approvedAssessment }
      : { kind, goal, platform, deadline: new Date(deadline).toISOString(),
          windows: windows.map(w => ({ start: new Date(w.start).toISOString(), minutes: w.minutes })),
          reading: readingEn ? ['ru', 'en'] : ['ru'], listening: audioEn ? ['ru', 'en'] : ['ru'], answer }
    return { course, origin, sourceEditionId: option?.sourceEditionId || null,
      profile: option?.profile ?? (schoolChoice === 'general' ? school?.general ?? null : null),
      school: schoolChoice !== 'general' && territory && year && subject
        ? { territory, year, subject, curriculum: option?.curriculum ?? null } : null,
      languages: { explanation, answer, reading: readingEn ? ['ru', 'en'] : ['ru'], audio: audioEn ? ['ru', 'en'] : ['ru'] },
      preparation, context, presentation, sessionsPerWeek: sessions, weeklyMinutes: minutes,
      windows: windows.map(w => ({ start: new Date(w.start).toISOString(), minutes: w.minutes })),
      deadline: new Date(deadline).toISOString() }
  }
  function validatedInput(): Input {
    if (['physics-9', 'science-ks3'].includes(course) && (!schoolChoice || !school)) throw new Error()
    if ([territory, year, subject].some(Boolean) &&
      (!territory || !year || !subject || !schoolChoice || !school)) throw new Error()
    if (windows.some(w => !w.start || w.minutes < 1) ||
      windows.some(w => new Date(w.start).getTime() + w.minutes * 60000 > new Date(deadline).getTime())) throw new Error()
    const ordered = [...windows].sort((a, b) => a.start.localeCompare(b.start))
    if (ordered.some((w, i) => i > 0 && new Date(ordered[i - 1].start).getTime() +
      ordered[i - 1].minutes * 60000 > new Date(w.start).getTime())) throw new Error()
    return input()
  }
  function startVoice() {
    try {
      const body = validatedInput()
      if (body.origin.kind !== 'request') return
      body.origin = { ...body.origin, goal: 'Голосовой черновик' }
      void write(key => learning('intentVoiceInit', {}, body, { key, csrf, version: 0 }), 'create')
    } catch { tell('Проверьте даты, непересекающиеся окна, срок и выбор программы.') }
  }
  async function write(fn: (key: string) => Promise<D['Receipt']>, kind: 'create' | 'turn' | 'preview' | 'select') {
    if (busy || sessionStorage.getItem(pendingKey)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(pendingKey, JSON.stringify({ key, kind, started: Date.now() } satisfies Pending))
    setUnresolved(true); setBusy(true); tell('')
    try {
      const r = await fn(key)
      if (['confirmed', 'rejected'].includes(r.state)) {
        sessionStorage.removeItem(pendingKey); setUnresolved(false); setMissing(false)
      }
      if (kind === 'create' && r.resourceId) {
        setId(r.resourceId); setLink(course, r.resourceId)
      } else if (kind === 'preview' && r.resourceId) {
        setPreviewId(r.resourceId); setLink(course, id, r.resourceId)
      } else if (kind === 'turn') {
        setMessage(''); setVoiceDraft(undefined); edit(false); confirmVersion(undefined); setPreview(undefined); setPreviewId(''); setLink(course, id)
      }
      if (r.state === 'rejected') tell('Действие отклонено. Проверьте актуальную версию.')
      else if (!['confirmed'].includes(r.state)) tell('Действие принято к обработке. Проверьте статус.')
      refresh(n => n + 1)
    } catch (error) {
      if (error instanceof LearningFailure && [401, 403, 404, 409, 422].includes(error.status)) {
        sessionStorage.removeItem(pendingKey); setUnresolved(false)
      }
      tell(error instanceof LearningFailure && error.status === 409
        ? 'Версия изменилась. Сверьте актуальный замысел перед новым действием.'
        : 'Исход не подтверждён. Проверьте статус, повторная отправка заблокирована.')
      refresh(n => n + 1)
    } finally { setBusy(false) }
  }
  async function closeMissingReceipt() {
    const stored = sessionStorage.getItem(pendingKey)
    if (!stored || busy) return
    const pending: Pending = JSON.parse(stored)
    if (Date.now() - pending.started < 90000) {
      tell('Подождите завершения исходного запроса и повторите сверку.')
      return
    }
    setBusy(true)
    try {
      try {
        await learning('operation', { key: pending.key })
        refresh(n => n + 1)
        return
      } catch (error) {
        if (!(error instanceof LearningFailure) || error.status !== 404) throw error
      }
      if (id) {
        await learning('intentView', { id })
        const current = await learning('intentSelection', { id })
        setSelection(current)
        if (['queued', 'preparing', 'unknown'].includes(current.status)) {
          tell('Выбор ещё проверяется. Повторная отправка заблокирована.')
          return
        }
      }
      sessionStorage.removeItem(pendingKey)
      setUnresolved(false); setMissing(false)
      tell('Квитанция не найдена. Сверьте показанные версии перед новым действием.')
      refresh(n => n + 1)
    } catch { tell('Не удалось завершить сверку. Повторите проверку статуса.') }
    finally { setBusy(false) }
  }
  async function findSchool() {
    setSchool(undefined); setSchoolChoice('')
    try {
      setSchool(await learning('schoolOptions', { territory, year, subject }))
    } catch { tell('Варианты программы недоступны. Проверьте введённые данные.') }
  }
  function restoreForm(v: Input) {
    setKind(v.origin.kind)
    if (v.origin.kind === 'request') {
      setGoal(v.origin.goal); setPlatform(v.origin.platform)
      const d = new Date(v.origin.deadline)
      setDeadline(new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16))
      if (v.origin.windows.length) setWindows(v.origin.windows.map(w => {
        const d = new Date(w.start)
        return { start: new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16), minutes: w.minutes }
      }))
    }
    if (v.deadline) {
      const d = new Date(v.deadline)
      setDeadline(new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16))
    }
    if (v.windows?.length) setWindows(v.windows.map(w => {
      const d = new Date(w.start)
      return { start: new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16), minutes: w.minutes }
    }))
    setPreparation(v.preparation); setContext(v.context); setPresentation(v.presentation)
    if (v.origin.kind !== 'request' && !v.windows?.length && v.sessionsPerWeek) {
      const n = Math.max(1, Math.min(20, v.sessionsPerWeek))
      setWindows(Array.from({ length: n }, (_, i) => ({
        start: localDate(i + 1), minutes: Math.max(1, Math.floor((v.weeklyMinutes || 60) / n)),
      })))
    }
    if (v.languages) {
      setReadingEn(v.languages.reading.includes('en')); setAudioEn(v.languages.audio.includes('en'))
      setAnswer(v.languages.answer); setExplanation(v.languages.explanation)
    }
    if (v.school) {
      setTerritory(v.school.territory); setYear(v.school.year); setSubject(v.school.subject)
      const savedChoice = v.school.curriculum?.id || 'general'
      void learning('schoolOptions', { territory: v.school.territory, year: v.school.year, subject: v.school.subject })
        .then(options => { setSchool(options); setSchoolChoice(savedChoice) })
        .catch(() => tell('Не удалось восстановить варианты школьной программы.'))
    } else {
      setTerritory(''); setYear(''); setSubject(''); setSchool(undefined); setSchoolChoice('')
    }
  }
  const form = <fieldset disabled={busy || unresolved} className="lc-field">
    <label>Основа программы <select value={kind} onChange={e => setKind(e.target.value as typeof kind)}>
      <option value="request">Моя цель</option><option value="template">Готовая программа</option>
      {course === 'physics-9' && <option value="import">Разрешённый внешний источник</option>}
    </select></label>
      {kind === 'request' && <>
      <label>Цель <textarea required value={goal} onChange={e => setGoal(e.target.value)}/></label>
      <label>Устройство <select value={platform} onChange={e => setPlatform(e.target.value)}>
        <option value="mobile">Телефон или планшет</option><option value="web">Компьютер</option>
      </select></label>
    </>}
    {kind === 'import' && <label><input type="checkbox" checked={approvedAssessment}
      onChange={e => setApprovedAssessment(e.target.checked)}/> Добавить разрешённую итоговую проверку</label>}
    <label>Срок <input required type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)}/></label>
    <fieldset><legend>Окна занятий</legend>
      {windows.map((w, i) => <div className="lc-row" key={i}>
        <label>Начало занятия {i + 1} <input required type="datetime-local" value={w.start}
          onChange={e => setWindows(old => old.map((v, j) => j === i ? { ...v, start: e.target.value } : v))}/></label>
        <label>Минут <input required type="number" min={1} max={480} value={w.minutes}
          onChange={e => setWindows(old => old.map((v, j) => j === i ? { ...v, minutes: +e.target.value } : v))}/></label>
        {windows.length > 1 && <button type="button" onClick={() => setWindows(old => old.filter((_, j) => j !== i))}>Удалить</button>}
      </div>)}
      <button type="button" disabled={windows.length >= 20} onClick={() => setWindows(old =>
        [...old, { start: localDate(old.length + 1), minutes: 30 }])}>Добавить окно</button>
      <p>{lessons(sessions)} · {minutes} мин в неделю · местное время</p>
    </fieldset>
    <label>Исходная подготовка <textarea value={preparation} onChange={e => setPreparation(e.target.value)}/></label>
    <label>Где применю знания <textarea value={context} onChange={e => setContext(e.target.value)}/></label>
    <label>Предпочитаемая подача <input value={presentation} onChange={e => setPresentation(e.target.value)}/></label>
    <label>Язык объяснения <select value={explanation} onChange={e => setExplanation(e.target.value)}>
      <option value="ru">Русский</option><option value="en">Английский</option></select></label>
    <label>Язык ответа <select value={answer} onChange={e => setAnswer(e.target.value)}>
      <option value="ru">Русский</option><option value="en">Английский</option></select></label>
    <label><input type="checkbox" checked={readingEn} onChange={e => setReadingEn(e.target.checked)}/> Читаю по-английски</label>
    <label><input type="checkbox" checked={audioEn} onChange={e => setAudioEn(e.target.checked)}/> Слушаю по-английски</label>
    {['physics-intro', 'physics-9', 'science-ks3'].includes(course) && <details open={['physics-9', 'science-ks3'].includes(course) || undefined}><summary>Школьная программа</summary>
      <p>Укажите обозначения из программы. Например, RU / 9 / Физика или England / Year 9 / Science.</p>
      <label>Территория <input placeholder="RU или England" value={territory} onChange={e => { setTerritory(e.target.value); setSchool(undefined); setSchoolChoice('') }}/></label>
      <label>Год обучения <input placeholder="9 или Year 9" value={year} onChange={e => { setYear(e.target.value); setSchool(undefined); setSchoolChoice('') }}/></label>
      <label>Предмет <input placeholder="Физика или Science" value={subject} onChange={e => { setSubject(e.target.value); setSchool(undefined); setSchoolChoice('') }}/></label>
      <button type="button" disabled={!territory || !year || !subject} onClick={() => void findSchool()}>Найти варианты</button>
      {!!school?.options.length && <label>Выберите программу <select required value={schoolChoice} onChange={e => setSchoolChoice(e.target.value)}>
        <option value="">Выберите вариант</option>
        {school.options.map(o => <option key={o.curriculum.id} value={o.curriculum.id} disabled={!o.sourceEditionId}>{o.system} · {o.coverage} · {o.source}{!o.sourceEditionId && ' · редакция недоступна'}</option>)}
      </select></label>}
      {school && !school.options.length && <div>
        <p>Для этих обозначений подтверждённая школьная программа не найдена.
          {school.general ? ' Можно выбрать общий курс без заявления о соответствии программе.' : ' Проверьте территорию, год и предмет.'}</p>
        {school.general?.id === course && <label><input type="checkbox" checked={schoolChoice === 'general'}
          onChange={e => setSchoolChoice(e.target.checked ? 'general' : '')}/> Использовать общий курс</label>}
        {school.general && school.general.id !== course && <button type="button" onClick={onGeneral}>
          Выбрать общий курс «Вводная физика»</button>}
      </div>}
    </details>}
  </fieldset>

  return <dialog ref={dialog} aria-labelledby="intent-title" onCancel={onClose}
    style={{ width: 'min(700px,94vw)', maxHeight: '90dvh', overflow: 'auto', borderRadius: 20, padding: 24 }}>
    <button type="button" style={{ float: 'right' }} onClick={onClose}>Закрыть</button>
    <h2 id="intent-title">Замысел обучения</h2>
    <p>Курс и зачисление появятся после вашего выбора программы.</p>
    {notice && <p role="status" className="lc-alert">{notice}</p>}
    {missing && <button type="button" disabled={busy} onClick={() => void closeMissingReceipt()}>
      Завершить сверку отсутствующей квитанции
    </button>}
    {(!id || editing) && <form onSubmit={e => {
      e.preventDefault()
      let body: Input
      try { body = validatedInput() }
      catch { tell('Проверьте даты, непересекающиеся окна, срок и выбор программы.'); return }
      if (id && view) void write(key => learning('intentTurn', { id },
        { text: message.trim() || 'Изменить параметры замысла', request: body,
          source: voiceDraft && message.trim() ? (voiceDraft.text === message && !voiceDraft.uncertain ? 'voice_transcript' : 'edited_transcript') : 'text',
          transcriptId: voiceDraft && message.trim() ? voiceDraft.id : null, confirmUnchanged: false },
        { key, csrf, version: view.version }), 'turn')
      else void write(key => learning('intentCreate', {}, body, { key, csrf, version: 0 }), 'create')
    }}>{form}
      {editing && <label>Комментарий к правке <textarea value={message} onChange={e => setMessage(e.target.value)}/></label>}
      {!id && kind === 'request' && <button type="button" disabled={busy || unresolved} onClick={startVoice}>
        Начать голосовой черновик</button>}
      <button className="primary" disabled={busy || unresolved} type="submit">{id ? 'Сохранить новую версию' : 'Начать обсуждение'}</button>
      {editing && <button type="button" onClick={() => edit(false)}>Отменить правку</button>}
    </form>}
    {view?.status === 'draft' && !editing && <section aria-label="Голосовой черновик замысла">
      <h3>Продиктуйте цель</h3>
      <p>Настройки сохранены. Цель начнёт обсуждаться после вашего подтверждения.</p>
      <CourseVoice scope={id + ':' + view.version} speeches={[]} canRecord
        issue={() => learning('intentVoiceCall', { id }, { consent: true },
          { csrf, version: view.version, key: crypto.randomUUID() })}
        restore={() => learning('intentVoiceDraft', { id })}
        onUse={(text, draft) => { setMessage(text); setVoiceDraft({ id: draft.id, text: draft.text, uncertain: draft.uncertain }) }}/>
      <form onSubmit={e => {
        e.preventDefault()
        if (!message.trim() || view.request.origin.kind !== 'request') return
        const request: Input = { ...view.request, origin: { ...view.request.origin, goal: message.trim() } }
        void write(key => learning('intentTurn', { id }, {
          text: message.trim(), request, confirmUnchanged: true,
          source: voiceDraft ? (voiceDraft.text === message && !voiceDraft.uncertain ? 'voice_transcript' : 'edited_transcript') : 'text',
          transcriptId: voiceDraft?.id || null,
        }, { key, csrf, version: view.version }), 'turn')
      }}>
        <label>Моя цель <textarea required value={message} onChange={e => setMessage(e.target.value)}/></label>
        <button disabled={busy || unresolved || !message.trim()}>Подтвердить цель и начать обсуждение</button>
      </form>
    </section>}
    {view && view.status !== 'draft' && !editing && <section>
      <h3>Обсуждение · версия {view.version}</h3>
      {view.messages.map((m, i) => <div className="lc-prompt" key={i}>
        <small>{m.role === 'teacher' ? 'Преподаватель' : 'Вы'}</small><TutorText text={m.text}/>
      </div>)}
      {view.status === 'pending' && <p role="status">Преподаватель готовит ответ. Можно закрыть окно и вернуться по ссылке.</p>}
      {['unknown', 'rejected'].includes(view.status) && <p role="alert">Обсуждение требует сверки.</p>}
      <section aria-label="Параметры замысла">
        <h4>Параметры замысла</h4>
        <p>{view.request.origin.kind === 'request' ? view.request.origin.goal
          : view.request.origin.kind === 'template' ? 'Готовая программа' : 'Внешний источник'}</p>
        <p>{view.request.weeklyMinutes || 'Не указано'} мин в неделю · {view.request.sessionsPerWeek ? lessons(view.request.sessionsPerWeek) : 'Число занятий не указано'}</p>
        {(view.request.deadline || view.request.origin.kind === 'request') && <>
          <p>Срок · {new Date(view.request.deadline || (view.request.origin.kind === 'request' ? view.request.origin.deadline : '')).toLocaleString('ru-RU')}</p>
          <ul>{(view.request.windows?.length ? view.request.windows : view.request.origin.kind === 'request' ? view.request.origin.windows : []).map((w, i) => <li key={i}>
            {new Date(w.start).toLocaleString('ru-RU')} · {w.minutes} мин
          </li>)}</ul>
        </>}
        {view.request.languages && <p>Объяснение · {languageName(view.request.languages.explanation)} · Ответ · {languageName(view.request.languages.answer)}
          {' · '}Чтение · {view.request.languages.reading.map(languageName).join(', ')} · Аудио · {view.request.languages.audio.map(languageName).join(', ')}</p>}
        {view.request.preparation && <p>Подготовка · {view.request.preparation}</p>}
        {view.request.context && <p>Применение · {view.request.context}</p>}
        {view.request.presentation && <p>Подача · {view.request.presentation}</p>}
        {view.request.school && <p>Школьная программа · {view.request.school.territory} · {view.request.school.year}
          {' · '}{view.request.school.subject} · {view.request.school.curriculum?.id || 'Общий курс'}</p>}
        <button disabled={busy || unresolved || view.status !== 'ready'} onClick={() => confirmVersion(view.version)}>
          {confirmedVersion === view.version ? 'Параметры подтверждены' : 'Подтвердить параметры'}
        </button>
        {view.status === 'waiting_input' && <button disabled={busy || unresolved} onClick={() =>
          void write(key => learning('intentTurn', { id }, {
            text: 'Подтверждаю текущие параметры', request: null, confirmUnchanged: true, source: 'text', transcriptId: null,
          }, { key, csrf, version: view.version }), 'turn')}>Подтвердить без изменений</button>}
      </section>
      <form onSubmit={e => {
        e.preventDefault()
        if (message.trim()) void write(key => learning('intentTurn', { id }, {
          text: message, request: null, source: voiceDraft
            ? (voiceDraft.text === message && !voiceDraft.uncertain ? 'voice_transcript' : 'edited_transcript') : 'text',
          transcriptId: voiceDraft?.id || null, confirmUnchanged: false,
        },
          { key, csrf, version: view.version }), 'turn')
      }}>
        <label>Ответ или уточнение <textarea required value={message} onChange={e => setMessage(e.target.value)}/></label>
        <button disabled={busy || unresolved || view.status === 'pending'}>Отправить уточнение</button>
      </form>
      <CourseVoice scope={id + ':' + view.version} speeches={view.speeches || []}
        canRecord={['ready', 'waiting_input'].includes(view.status)}
        issue={() => learning('intentVoiceCall', { id }, { consent: true },
          { csrf, version: view.version, key: crypto.randomUUID() })}
        restore={() => learning('intentVoiceDraft', { id })}
        onUse={(text, draft) => { setMessage(text); setVoiceDraft({ id: draft.id, text: draft.text, uncertain: draft.uncertain }) }}/>
      <button disabled={busy || unresolved} onClick={() => { restoreForm(view.request); edit(true) }}>Изменить замысел</button>
      <button disabled={busy || unresolved || view.status !== 'ready' || confirmedVersion !== view.version} onClick={() =>
        void write(key => learning('intentPreview', { id }, {}, { key, csrf, version: view.version }), 'preview')}>
        Подготовить предпросмотр
      </button>
      <h3>Версии программы</h3>
      {view.previews.map(p => <button key={p.id} onClick={() => {
        setPreviewId(p.id); setLink(course, id, p.id)
      }}>Версия {p.version} · {p.status === 'ready' ? 'готова' : p.status === 'pending' ? 'в работе' : 'есть пробелы'}</button>)}
    </section>}
    {preview && <section aria-label="Предпросмотр программы">
      <h3>{preview.title} · версия {preview.version}</h3>
      <IntentReadiness key={account + ':' + preview.id} preview={preview} account={account} csrf={csrf}
        refresh={async () => {
          const next = await learning('intentPreviewView', { id, previewId: preview.id })
          setPreview(old => old?.id === next.id ? next : old)
        }}/>
      <p>Нагрузка всей программы · {preview.schedule?.requiredMinutes ?? preview.minutes} мин</p>
      <p>Доступно до срока · {preview.schedule?.availableMinutes ?? preview.windows.reduce((n, w) => n + w.minutes, 0)} мин
        {' · '}{preview.windows.map(w => w.minutes + ' мин').join(', ')}</p>
      {(preview.schedule?.missingMinutes || 0) > 0 && <div className="lc-alert">
        <p role="status">До срока не хватает {preview.schedule!.missingMinutes} мин. Остаток можно пройти позже.</p>
        <label><input type="checkbox" checked={carryover} onChange={e => setCarryover(e.target.checked)}/>
          Начать сейчас с переносом остатка</label>
      </div>}
      <button type="button" onClick={() => {
        if (!view) return
        restoreForm(view.request); edit(true); setPreviewId(''); setPreview(undefined); setLink(course, id)
      }}>Изменить окна занятий</button>
      <p>Чтение · {preview.reading.map(languageName).join(', ')} · Аудио · {preview.listening.map(languageName).join(', ')}</p>
      <ul>{preview.goals.map(g => <li key={g.id}><strong>{g.title}</strong> · {g.required ? 'Обязательно' : 'Дополнительно'}
        <p>{sentence(g.reason)}</p><p>Первая проба · {sentence(g.firstProbe)}</p><p>{g.availability}</p>
        {!!g.sources?.length && <p>Материалы · {[...new Set(g.sources.map(sourceName))].join(', ')}</p>}
        {!!g.prerequisites.length && <p>Сначала · {g.prerequisites.map(id => preview.goals.find(x => x.id === id)?.title || 'Предварительная цель').join(', ')}</p>}
      </li>)}</ul>
      {!!preview.comparison.length && <><h4>Изменения</h4><ul>{preview.comparison.map((c, i) => <li key={i}>{comparisonText(c)}</li>)}</ul></>}
      {!!preview.gaps.length && <p role="alert">{preview.gaps.join(' · ')}</p>}
      <button className="primary" disabled={busy || unresolved || preview.status !== 'ready' ||
        !!preview.readiness?.blocks.some(b => b.required && b.status !== 'ready') ||
        ((preview.schedule?.missingMinutes || 0) > 0 && !carryover) ||
        confirmedVersion !== view?.version || selection?.status === 'active'}
        onClick={() => void write(key => learning('intentSelect', { id }, {
          previewId: preview.id, previewVersion: preview.version, digest: preview.digest, teacherId: teacher, capabilities,
          acceptCarryover: carryover,
        }, { key, csrf, version: view!.version }), 'select')}>Согласиться и начать эту программу</button>
    </section>}
    {selection?.status === 'active' && selection.enrollmentId &&
      <button className="primary" onClick={() => onOpen(selection.enrollmentId!)}>Открыть занятие</button>}
    {selection && ['queued', 'preparing', 'unknown'].includes(selection.status) &&
      <p role="status">Сверяем личный путь. Повторный запуск не требуется.</p>}
    <button type="button" onClick={() => { tell(''); refresh(n => n + 1) }}>Проверить статус</button>
  </dialog>
}
