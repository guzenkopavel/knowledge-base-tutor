import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

const categories: Record<D['ExplanationReportInput']['category'], string> = {
  fact: 'Фактическая ошибка', delivery: 'Проблема показа или звука',
  recognition: 'Ошибка распознавания', insufficient: 'Недостаточно данных', other: 'Другое',
}
const statuses = { pending: 'Ожидает разбора', correct: 'Исправлено', dismiss: 'Без исправления' }

function useWrite(scope: string, reload: () => Promise<void>) {
  const storage = 'explanation-operation:' + scope
  const [pending, setPending] = useState(() => !!sessionStorage.getItem(storage))
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  async function reconcile() {
    const key = sessionStorage.getItem(storage)
    if (!key) return
    setBusy(true)
    try {
      const receipt = await learning('operation', { key })
      if (!['confirmed', 'rejected'].includes(receipt.state)) {
        tell('Исход требует сверки. Повторная отправка заблокирована.'); return
      }
      await reload()
      sessionStorage.removeItem(storage); setPending(false)
      tell(receipt.state === 'confirmed' ? 'Запись сохранена.' : 'Действие отклонено.')
    } catch { tell('Квитанция недоступна. Повторная отправка заблокирована.') }
    finally { setBusy(false) }
  }
  async function write(send: (key: string) => Promise<D['Receipt']>) {
    if (busy || sessionStorage.getItem(storage)) return false
    const key = crypto.randomUUID()
    sessionStorage.setItem(storage, key); setPending(true); setBusy(true); tell('')
    try {
      const receipt = await send(key)
      if (!['confirmed', 'rejected'].includes(receipt.state)) {
        tell('Исход требует сверки. Повторная отправка заблокирована.'); return false
      }
      await reload()
      sessionStorage.removeItem(storage); setPending(false)
      tell(receipt.state === 'confirmed' ? 'Запись сохранена.' : 'Действие отклонено.')
      return receipt.state === 'confirmed'
    } catch (error) {
      if (error instanceof LearningFailure && error.status >= 400 && error.status < 500 && error.status !== 408) {
        sessionStorage.removeItem(storage); setPending(false)
        await reload().catch(() => {})
        tell('Действие отклонено. Проверьте актуальное состояние.')
      } else tell('Исход требует сверки. Повторная отправка заблокирована.')
      return false
    } finally { setBusy(false) }
  }
  return { write, reconcile, pending, busy, notice }
}

export function ExplanationFeedback({ id, account, csrf, refresh }: {
  id: string; account: string; csrf: string; refresh: () => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<D['ExplanationReports']>()
  const [error, setError] = useState(false)
  const [target, setTarget] = useState('')
  const [category, setCategory] = useState<D['ExplanationReportInput']['category']>('fact')
  const [reason, setReason] = useState('')
  const readSequence = useRef(0)
  async function load() {
    const sequence = ++readSequence.current
    try {
      const result = await learning('explanationReports', { id })
      if (sequence === readSequence.current) { setData(result); setError(false) }
    } catch {
      if (sequence === readSequence.current) { setData(undefined); setError(true) }
      throw Error('unavailable')
    }
  }
  async function sync() { await load(); await refresh() }
  const action = useWrite([account, id].join(':'), sync)
  useEffect(() => {
    if (!open) return
    let live = true
    const update = () => {
      if (!live || document.hidden) return
      void sync().catch(() => {})
    }
    update()
    const timer = setInterval(update, 10000)
    window.addEventListener('focus', update)
    return () => { live = false; clearInterval(timer); window.removeEventListener('focus', update) }
    // The enrollment is keyed by its owner and id in the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, account, open])
  return <details className="lc-field" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Сообщить об ошибке объяснения</summary>
    <p>Жалобу увидит назначенный проверяющий. Решение по работе пересматривается отдельно.</p>
    {error && <p role="alert">Разбор объяснений недоступен.</p>}
    <button type="button" onClick={() => void sync().catch(() => {})}>Обновить объяснения</button>
    {data && <>
      <form onSubmit={e => { e.preventDefault(); if (!target || !reason.trim()) return
        void action.write(key => learning('explanationReport', { id }, {
          messageId: target, category, reason: reason.trim(),
        }, { csrf, key, version: data.version })).then(ok => { if (ok) { setReason(''); setTarget('') } })
      }}>
        <label>Объяснение <select aria-label="Объяснение" value={target} onChange={e => setTarget(e.target.value)} required>
          <option value="">Выберите объяснение</option>
          {data.targets.filter(t => !data.reports.some(r => r.messageId === t.id)).map(t =>
            <option key={t.id} value={t.id}>{t.text}</option>)}
        </select></label>
        <label>Причина <select value={category} onChange={e => setCategory(e.target.value as typeof category)}>
          {Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>Что произошло <textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={4096} required/></label>
        <button disabled={action.busy || action.pending || !target || !reason.trim()}>Отправить жалобу</button>
      </form>
      {data.reports.map(r => <article key={r.id}>
        <strong>{categories[r.category]} · {statuses[r.status]}</strong><p>{r.reason}</p>
        {r.correction && <p>Исправление для вас · {r.correction}</p>}
        {r.resolutionReason && <p>Результат разбора · {r.resolutionReason}</p>}
      </article>)}
    </>}
    {action.pending && <button type="button" disabled={action.busy} onClick={() => void action.reconcile()}>Проверить квитанцию</button>}
    {action.notice && <p role="status">{action.notice}</p>}
  </details>
}

export function ExplanationQueue({ account, csrf }: { account: string; csrf: string }) {
  const [data, setData] = useState<D['ExplanationReviews']>()
  const [error, setError] = useState(false)
  const readSequence = useRef(0)
  async function load() {
    const sequence = ++readSequence.current
    try {
      const result = await learning('explanationReviews', {})
      if (sequence === readSequence.current) { setData(result); setError(false) }
    } catch {
      if (sequence === readSequence.current) { setData(undefined); setError(true) }
      throw Error('unavailable')
    }
  }
  const action = useWrite('review:' + account, load)
  useEffect(() => { void load().catch(() => {}) }, [account])
  return <section className="lc-field" aria-label="Жалобы на объяснения">
    <h2>Жалобы на объяснения</h2>
    <button type="button" onClick={() => void load().catch(() => {})}>Обновить жалобы</button>
    {error && <p role="alert">Жалобы недоступны.</p>}
    {data && !data.reports.length && <p>Назначенных жалоб нет.</p>}
    {data?.reports.map(r => <article key={r.id}>
      <h3>{categories[r.category]} · {statuses[r.status]}</h3><p>{r.reason}</p>
      {r.status === 'pending' && <form onSubmit={e => {
        e.preventDefault()
        const form = new FormData(e.currentTarget)
        void action.write(key => learning('explanationResolve', { reportId: r.id }, {
          resolution: String(form.get('resolution')) as 'correct' | 'dismiss',
          correction: String(form.get('correction') || ''), reason: String(form.get('reason') || ''),
        }, { csrf, key, version: r.revision }))
      }}>
        <label>Решение <select name="resolution"><option value="correct">Исправить объяснение</option>
          <option value="dismiss">Отклонить жалобу</option></select></label>
        <label>Исправленный текст <textarea name="correction" maxLength={4096}/></label>
        <label>Основание решения <textarea name="reason" maxLength={4096} required/></label>
        <button disabled={action.busy || action.pending}>Сохранить решение</button>
      </form>}
    </article>)}
    {action.pending && <button disabled={action.busy} onClick={() => void action.reconcile()}>Проверить квитанцию</button>}
    {action.notice && <p role="status">{action.notice}</p>}
  </section>
}
