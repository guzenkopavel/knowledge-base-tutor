import { useEffect, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

const meetingStatus: Record<D['MeetingReviewView']['status'], string> = {
  queued: 'Ожидает разбора', unknown: 'Исход требует сверки',
  review: 'Нужен разбор', complete: 'Разбор завершён',
}
const criterionStatus: Record<D['MeetingCriterionReview']['status'], string> = {
  pending: 'Ожидает решения', training: 'Тренировка', confirmed: 'Подтверждено',
  needs_fresh: 'Нужна свежая самостоятельная проба', uncertain: 'Нужно уточнение',
  revoked: 'Подтверждение отозвано', disputed: 'Оспаривается', superseded: 'Есть новое решение',
}

function ReviewRetry({ id, meetingId, submissionId, version, csrf, refresh }: {
  id: string; meetingId: string; submissionId: string; version: number; csrf: string; refresh: () => void
}) {
  const slot = 'meeting-review-retry:' + id + ':' + meetingId + ':' + submissionId
  const [key, setKey] = useState(() => localStorage.getItem(slot))
  const [busy, setBusy] = useState(false)
  const [settled, setSettled] = useState(false)
  const [notice, setNotice] = useState('')
  async function retry() {
    if (busy || settled || localStorage.getItem(slot)) return
    const requestKey = crypto.randomUUID()
    localStorage.setItem(slot, requestKey)
    setKey(requestKey); setBusy(true); setNotice('')
    try {
      const receipt = await learning('meetingReviewRetry', { id, meetingId }, { submissionId }, { csrf, version, key: requestKey })
      if (receipt.key !== requestKey || receipt.resourceId !== submissionId || receipt.state !== 'confirmed')
        throw new LearningFailure('unknown', 0, requestKey)
      setSettled(true)
      localStorage.removeItem(slot); setKey(null)
      setNotice('Повторный разбор запрошен. Проверяем состояние.')
      refresh()
    } catch (e) {
      if (e instanceof LearningFailure && e.status > 0 && e.status < 500) {
        localStorage.removeItem(slot); setKey(null)
        setNotice('Запрос отклонён. Обновите разбор перед новым действием.'); refresh()
      } else setNotice('Исход запроса неизвестен. Сверьте квитанцию.')
    } finally { setBusy(false) }
  }
  async function check() {
    if (!key || busy) return
    setBusy(true)
    try {
      const receipt = await learning('operation', { key })
      if (receipt.key !== key || receipt.resourceId !== submissionId) {
        setNotice('Квитанция не совпала с работой. Повторная отправка заблокирована.')
      } else if (['queued', 'waiting', 'unknown'].includes(receipt.state)) {
        setNotice('Разбор ещё обрабатывается или требует сверки.')
      } else {
        setSettled(true)
        localStorage.removeItem(slot); setKey(null)
        setNotice('Квитанция проверена. Обновляем разбор.'); refresh()
      }
    } catch { setNotice('Квитанция недоступна. Повторная отправка заблокирована.') }
    finally { setBusy(false) }
  }
  return <div>
    {key ? <button type="button" disabled={busy} onClick={() => void check()}>Сверить квитанцию разбора</button>
      : <button type="button" disabled={busy || settled} onClick={() => void retry()}>Повторить разбор работы</button>}
    {notice && <p role="status">{notice}</p>}
  </div>
}

export default function MeetingReview({ id, meetingId, csrf, onRecords }: {
  id: string; meetingId: string; csrf: string; onRecords: () => void
}) {
  const scope = id + ':' + meetingId
  const [result, setResult] = useState<{ scope: string; review: D['MeetingReviewView'] }>()
  const review = result?.scope === scope ? result.review : undefined
  const [unavailable, setUnavailable] = useState(false)
  const [revision, reload] = useState(0)
  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setResult(undefined); setUnavailable(false)
    async function load() {
      try {
        const value = await learning('meetingReview', { id, meetingId })
        if (!active) return
        setResult({ scope, review: value }); setUnavailable(false)
        if (value.status !== 'complete' || value.pending.length)
          timer = setTimeout(() => void load(), 8000)
      } catch {
        if (active) { setResult(undefined); setUnavailable(true) }
      }
    }
    void load()
    return () => { active = false; if (timer) clearTimeout(timer) }
  }, [id, meetingId, revision, scope])
  return <section className="lc-field" aria-label="Разбор встречи">
    <h2>Разбор встречи</h2>
    <p>Разбор использует только принятые сдачи. Черновики остаются черновиками.</p>
    <button type="button" onClick={() => reload(n => n + 1)}>Обновить разбор</button>{' '}
    <button type="button" onClick={onRecords}>Работы и портфолио</button>
    {unavailable && <p role="alert">Разбор недоступен. Состояние сдачи не изменилось.</p>}
    {!review && !unavailable && <p role="status">Загружаем разбор…</p>}
    {review && <>
      <p role="status">{meetingStatus[review.status]}</p>
      {review.pending.includes('unknown') && <p role="alert">
        Исход одной из отправок неизвестен. Не отправляйте её повторно до сверки.
      </p>}
      {!review.submissions.length && <p>Принятых работ пока нет.</p>}
      {review.submissions.map((submission, index) => <article key={submission.submissionId}>
        <h3>Работа {index + 1} · версия {submission.workRevision}</h3>
        <p>{submission.status === 'processing' ? 'Проверяется' : meetingStatus[submission.status]}</p>
        {submission.nativeVerdict !== undefined && <p>Общий вердикт преподавателя · {
          submission.nativeVerdict === 'correct' ? 'верно' : submission.nativeVerdict === 'incorrect'
            ? 'неверно' : submission.nativeVerdict === 'partial' ? 'частично' : 'не определён'
        }. Решения по отдельным критериям приведены ниже.</p>}
        {submission.canRetry && <ReviewRetry key={submission.submissionId} {...{ id, meetingId, csrf }}
          submissionId={submission.submissionId} version={review.revision} refresh={() => reload(n => n + 1)}/>}
        <ul>{submission.criteria.map(criterion => <li key={criterion.criterionId}>
          <strong>{criterion.title}</strong> · {criterionStatus[criterion.status]} · версия {criterion.criterionRevision}
          {criterion.decisionRevision && <> · решение {criterion.decisionRevision}</>}
          {criterion.numericValue !== null && <p>Числовое значение · {criterion.numericValue}</p>}
          {criterion.unitRequired && <p>Для подтверждения требуется единица измерения.</p>}
          {criterion.reason && <p>{criterion.reason}</p>}
          {criterion.nextStep && <p>Далее · {criterion.nextStep}</p>}
        </li>)}</ul>
      </article>)}
    </>}
  </section>
}

export function MeetingHistory({ id, currentId, csrf, onRecords }: {
  id: string; currentId?: string; csrf: string; onRecords: () => void
}) {
  const [result, setResult] = useState<{ id: string; ids: string[] }>()
  const [selection, select] = useState<{ id: string; meeting: string }>()
  const ids = result?.id === id ? result.ids : []
  const selected = selection?.id === id ? selection.meeting : ''
  const [unavailable, setUnavailable] = useState(false)
  const [revision, reload] = useState(0)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let active = true
    setResult(undefined); select(undefined); setUnavailable(false)
    if (!open) return
    learning('meetingReviews', { id }).then(value => {
      if (active) { setResult({ id, ids: value.meetingIds }); setUnavailable(false) }
    }).catch(() => { if (active) { setResult(undefined); setUnavailable(true) } })
    return () => { active = false }
  }, [id, currentId, revision, open])
  const past = ids.filter(value => value !== currentId)
  return <details className="lc-field" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>История разборов встреч</summary>
    <button type="button" onClick={() => reload(n => n + 1)}>Обновить историю</button>
    {unavailable && <p role="alert">История встреч недоступна.</p>}
    {!unavailable && !past.length && <p>Предыдущих закрытых встреч пока нет.</p>}
    {past.map((value, index) => <button type="button" key={value}
      aria-pressed={selected === value} onClick={() => select({ id, meeting: value })}>Встреча {index + 1}</button>)}
    {past.includes(selected) && <MeetingReview key={selected} id={id} meetingId={selected} {...{ csrf, onRecords }}/>}
  </details>
}
