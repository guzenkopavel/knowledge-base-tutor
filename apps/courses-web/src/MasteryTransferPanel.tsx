import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

type Pending = { key: string; action: 'prepare' | 'commit' | 'cancel'; id?: string }
const provider = { deeptutor: 'DeepTutor', portable: 'Локальный исполнитель' }
const status = { frozen: 'Подготовка', prepared: 'Готово к подтверждению', paused: 'Нужна сверка',
  switched: 'Переключено', cancelled: 'Отменено' }

export default function MasteryTransferPanel({ id, account, csrf, refresh }: {
  id: string; account: string; csrf: string; refresh: () => Promise<void>
}) {
  const storage = ['mastery-transfer', account, id].join(':')
  const [index, setIndex] = useState<D['MasteryTransferIndex']>()
  const [pending, setPending] = useState<Pending | null>(() => {
    try { return JSON.parse(sessionStorage.getItem(storage) || 'null') as Pending | null }
    catch { return null }
  })
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  const sequence = useRef(0)
  const locked = useRef(false)
  function remember(value: Pending | null) {
    if (value) sessionStorage.setItem(storage, JSON.stringify(value))
    else sessionStorage.removeItem(storage)
    setPending(value)
  }
  async function load() {
    const n = ++sequence.current
    try {
      const value = await learning('masteryTransfers', { id })
      if (n === sequence.current) setIndex(value)
      return value
    } catch (error) {
      if (n === sequence.current) setIndex(undefined)
      throw error
    }
  }
  useEffect(() => { void load().catch(() => {}) }, [id])

  async function reconcile() {
    if (locked.current) return
    const saved = pending
    locked.current = true; setBusy(true)
    try {
      const current = await load()
      const transfer = saved?.action === 'prepare'
        ? current.transfers.find(t => t.requestKey === saved.key)
        : current.transfers.find(t => t.id === saved?.id)
      const resolved = !saved || (saved.action === 'prepare' ? !!transfer :
        transfer?.status === (saved.action === 'commit' ? 'switched' : 'cancelled'))
      if (resolved) {
        remember(null); tell('Состояние переноса сверено.')
        await refresh()
      } else tell('Исход действия требует сверки. Повторная отправка заблокирована.')
    } catch { tell('Состояние переноса недоступно. Повторная отправка заблокирована.') }
    finally { locked.current = false; setBusy(false) }
  }
  async function write(action: Pending['action'], transfer?: D['MasteryTransferView']) {
    if (!index?.canTransfer || locked.current || pending || sessionStorage.getItem(storage)) return
    const key = crypto.randomUUID()
    const operation: Pending = { key, action, id: transfer?.id }
    remember(operation); locked.current = true; setBusy(true); tell('')
    try {
      if (action === 'prepare') {
        const previous = index.transfers.find(t => t.status === 'switched')
        const target = previous?.target === 'portable' ? 'deeptutor' : 'portable'
        await learning('masteryTransferPrepare', { id }, { target, rollbackOf: previous?.id || null },
          { csrf, key, version: index.version })
      } else {
        if (!transfer) throw Error('missing transfer')
        await learning('masteryTransferMove', { id, transferId: transfer.id }, { action },
          { csrf, key, version: transfer.revision })
      }
      remember(null)
      await load(); await refresh()
      tell('Состояние переноса обновлено.')
    } catch (error) {
      // A lost response may still have committed. Read the index before any
      // further action and retain the key for explicit reconciliation.
      if (error instanceof LearningFailure && error.status >= 400 && error.status < 500 && error.status !== 408) {
        try {
          const current = await load()
          const found = action === 'prepare' && current.transfers.some(t => t.requestKey === key)
          if (!found) remember(null)
          tell(error.status === 409 && error.code === 'transfer_consent_active'
            ? 'Перенос не произошёл. Завершите текущую работу у прежнего преподавателя, затем снова подготовьте перенос.'
            : 'Действие не подтверждено. Проверьте состояние переноса.')
        } catch { tell('Состояние переноса недоступно. Проверьте квитанцию.') }
      } else tell('Исход действия требует сверки. Повторная отправка заблокирована.')
    } finally { locked.current = false; setBusy(false) }
  }
  if (!index?.canTransfer && !pending) return null
  const active = index?.transfers.find(t => ['frozen', 'prepared', 'paused'].includes(t.status))
  const previous = index?.transfers.find(t => t.status === 'switched')
  return <details className="lc-field">
    <summary>Перенос исполнителя занятия</summary>
    <p>Подготовка останавливает запись в этом занятии. Переключение требует отдельного подтверждения.</p>
    {pending && <button disabled={busy} onClick={() => void reconcile()}>Проверить состояние переноса</button>}
    {!pending && index?.canTransfer && !active && <button disabled={busy} onClick={() => void write('prepare')}>
      {previous ? 'Подготовить возврат к ' + provider[previous.source] : 'Подготовить перенос к локальному исполнителю'}
    </button>}
    {index?.transfers.map(t => <article key={t.id}>
      <h3>{provider[t.source]} → {provider[t.target]}</h3>
      <p>{status[t.status]} · поколение {t.generation} · версия {t.revision}</p>
      {t.report.verified && <p>Снимок проверен.</p>}
      {t.report.delta && <p>После предыдущего переключения появились изменения. Они включены в сверку.</p>}
      {t.checksum && <p>Контрольная сумма · {t.checksum}</p>}
      {active?.id === t.id && <>
        <button disabled={busy || !!pending} onClick={() => void write('commit', t)}>
          {t.status === 'paused' ? 'Повторить сверку и переключить' : 'Подтвердить переключение'}
        </button>{' '}
        <button disabled={busy || !!pending} onClick={() => void write('cancel', t)}>Отменить перенос</button>
      </>}
    </article>)}
    {notice && <p role="status">{notice}</p>}
  </details>
}
