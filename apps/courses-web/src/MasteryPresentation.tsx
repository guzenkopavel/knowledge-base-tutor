import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'
import PresentationSurface, { type Command, type Address } from './PresentationSurface'
import { lessonCapabilities } from './lesson-capabilities'
import { readMastery } from './mastery-read'

type Props = {
  id: string; account: string; csrf: string; generation: number; version: number
  presentation: D['PresentationView']; refresh: () => Promise<void>
  onHelp: (address: { id: string; revision: number }) => void
  transferFields: { id: string; label: string }[]
  onTransfer: (transfer: D['PresentationTransfer']) => Promise<void>
}
function addressFrom(value: D['PresentationView']['address']): Address | null {
  const keys = Object.keys(value)
  if (!keys.length) return {}
  if (keys.length !== 1) return null
  if (typeof value.time === 'number') return { time: value.time }
  if (typeof value.event === 'string') return { event: value.event }
  if (Array.isArray(value.interval) && value.interval.length === 2) return { interval: value.interval }
  return null
}

// Controls and delivery have separate receipts. A lost control response is
// reconciled by its operation key. Delivery sequence is stable across clients.
export default function MasteryPresentation({ id, account, csrf, generation, version, presentation: p, refresh, onHelp, transferFields, onTransfer }: Props) {
  const storage = ['presentation-control', account, id, p.id].join(':')
  const observationStorage = storage + ':observe'
  const [pending, setPending] = useState(() => !!sessionStorage.getItem(storage))
  const [observePending, setObservePending] = useState(() => !!sessionStorage.getItem(observationStorage))
  const [notice, tell] = useState('')
  const [field, setField] = useState('')
  const [transferring, setTransferring] = useState(false)
  const [confirmedSelection, setConfirmedSelection] = useState('')
  const selectionKey = JSON.stringify([p.id, p.version, p.revision, p.control.selection])
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const observations = useRef<Promise<unknown>>(Promise.resolve())
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; if (refreshTimer.current) clearTimeout(refreshTimer.current) }
  }, [])
  function scheduleRefresh() {
    if (refreshTimer.current) clearTimeout(refreshTimer.current)
    refreshTimer.current = setTimeout(() => { if (mounted.current) void refresh().catch(() => {}) }, 200)
  }
  const base = { generation, actionId: p.actionId, presentationId: p.id,
    presentationVersion: p.version, revision: p.revision }
  async function reconcile() {
    const key = sessionStorage.getItem(storage)
    if (!key) { setPending(false); return }
    try {
      const r = await learning('operation', { key })
      if (!['confirmed', 'rejected'].includes(r.state)) {
        tell('Исход управления ещё проверяется.'); return
      }
      sessionStorage.removeItem(storage); setPending(false)
      await refresh()
      tell(r.state === 'confirmed' ? 'Управление сверено.' : 'Изменение отклонено.')
    } catch { tell('Квитанция пока недоступна. Повторная команда не отправлена.') }
  }
  async function reconcileObservation() {
    const key = sessionStorage.getItem(observationStorage)
    if (!key) { setObservePending(false); return }
    try {
      const r = await learning('operation', { key })
      if (!['confirmed', 'rejected'].includes(r.state)) {
        tell('Исход показа ещё проверяется.'); return
      }
      sessionStorage.removeItem(observationStorage); setObservePending(false)
      await refresh()
      tell(r.state === 'confirmed' ? 'Показ сверён.' : 'Показ не подтверждён. Можно проверить его заново.')
    } catch { tell('Квитанция показа пока недоступна. Повторная отправка заблокирована.') }
  }
  async function control(value: Command) {
    if (sessionStorage.getItem(storage)) throw Error('pending')
    const key = crypto.randomUUID()
    sessionStorage.setItem(storage, key); setPending(true); tell('')
    try {
      const r = await learning('masteryPresentationControl', { id }, {
        ...base, control: value as D['PresentationControl']['control'], toolCapabilities: lessonCapabilities(),
      }, { csrf, version, key })
      if (r.state !== 'confirmed') { tell('Изменение требует сверки.'); throw Error('pending') }
      sessionStorage.removeItem(storage); setPending(false)
      await refresh()
    } catch (e) {
      if (e instanceof LearningFailure && e.status > 0) {
        sessionStorage.removeItem(storage); setPending(false)
        await refresh().catch(() => {})
        tell('Версия управления изменилась. Состояние обновлено.')
      } else tell('Исход управления неизвестен. Проверьте квитанцию.')
      throw e
    }
  }
  function shown(part: string, address: Address, revision: number): Promise<boolean> {
    // Two tabs may observe simultaneously. Read the authoritative sequence
    // immediately before each write and retry only a definitive conflict.
    const observe = async () => {
      if (sessionStorage.getItem(storage) || sessionStorage.getItem(observationStorage)) return false
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const view = await readMastery(id)
          const current = view.presentations?.find(x => x.id === p.id)
          if (!current || current.version !== p.version || current.revision !== revision ||
              view.version !== version) { scheduleRefresh(); return false }
          const mark = part.startsWith('mark:') ? part.slice(5) : undefined
          const selectionPart = part.startsWith('selection:') ? part.slice('selection:'.length) : undefined
          const key = crypto.randomUUID()
          sessionStorage.setItem(observationStorage, key); setObservePending(true)
          const r = await learning('masteryPresentationObserve', { id }, {
            ...base, revision, sequence: current.nextSequence, toolCapabilities: lessonCapabilities(),
            receipt: { kind: 'shown', parts: mark ? [] : [selectionPart || part] as D['PresentationReceipt']['parts'],
              markIds: mark ? [mark] : [], address: address as D['PresentationReceipt']['address'],
              selection: selectionPart ? p.control.selection : null },
          }, { csrf, version, key })
          if (r.state !== 'confirmed') { tell('Исход показа требует сверки.'); return false }
          sessionStorage.removeItem(observationStorage); setObservePending(false)
          if (selectionPart) setConfirmedSelection(selectionKey)
          scheduleRefresh()
          return true
        } catch (e) {
          if (e instanceof LearningFailure && e.status > 0) {
            sessionStorage.removeItem(observationStorage); setObservePending(false)
            if (e.status === 409) continue
          }
          if (sessionStorage.getItem(observationStorage)) tell('Исход показа неизвестен. Проверьте квитанцию.')
          break
        }
      }
      scheduleRefresh()
      return false
    }
    const result = observations.current.then(observe, observe)
    observations.current = result
    return result
  }
  async function consent(decision: 'accept' | 'decline') {
    if (sessionStorage.getItem(storage)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storage, key); setPending(true); tell('')
    try {
      const r = await learning('masteryPresentationConsent', { id }, { ...base, decision }, { csrf, version, key })
      if (r.state !== 'confirmed') { tell('Выбор требует сверки.'); return }
      sessionStorage.removeItem(storage); setPending(false)
      await refresh()
      tell(decision === 'accept' ? 'Согласие сохранено. Чтобы запросить сравнение, задайте вопрос преподавателю.'
        : 'Сравнение отклонено. Нейтральный показ доступен.')
    } catch (e) {
      if (e instanceof LearningFailure && e.status > 0) {
        sessionStorage.removeItem(storage); setPending(false)
        await refresh().catch(() => {})
        tell('Выбор отклонён. Проверьте актуальное состояние.')
      } else tell('Исход выбора неизвестен. Проверьте квитанцию.')
    }
  }
  const target = addressFrom(p.address), actual = addressFrom(p.control.address)
  if (!target || !actual) return <p role="alert">Адрес представления недоступен.</p>
  const presentation = { ...p, address: target, control: { ...p.control, address: actual } }
  const partId = transferFields.length === 1 ? transferFields[0].id : field
  return <section aria-label="Показ преподавателя">
    <PresentationSurface presentation={presentation} onControl={control} onShown={shown}
      onHelp={revision => onHelp({ id: p.id, revision })}/>
    {p.control.selection && p.status === 'shown' && transferFields.length > 0 &&
      <section aria-label="Добавление выбора в работу">
        <h3>Добавить выбранное в работу</h3>
        {transferFields.length > 1 && <label>Часть работы <select value={field} onChange={e => setField(e.target.value)}>
          <option value="">Выберите часть</option>
          {transferFields.map(f => <option key={f.id} value={f.id}>{f.label}</option>)}
        </select></label>}
        {confirmedSelection !== selectionKey && <p>Покажите выбранную отметку на опоре, чтобы добавить её в работу.</p>}
        <button disabled={!partId || pending || observePending || transferring || confirmedSelection !== selectionKey} onClick={() => {
          setTransferring(true)
          void onTransfer({ presentationId: p.id, presentationVersion: p.version, revision: p.revision, partId })
            .catch(() => tell('Выбор не добавлен. Проверьте состояние занятия.'))
            .finally(() => setTransferring(false))
        }}>Добавить выбранное в черновик</button>
      </section>}
    {p.public.template === 'appsec.timeline@1' && p.public.mode === 'training' && p.consent === 'available' &&
      <section aria-label="Согласие на сравнение">
        <h3>Открыть сравнение макетов?</h3>
        <p>Дополнительное сравнение может раскрыть часть решения. Выберите, хотите ли вы увидеть его в тренировке.</p>
        <button disabled={pending} onClick={() => void consent('accept')}>Согласиться на сравнение</button>
        <button disabled={pending} onClick={() => void consent('decline')}>Оставить нейтральный показ</button>
      </section>}
    {p.consent === 'declined' && <p>Сравнение отклонено.</p>}
    {p.consent === 'accepted' && <p>Согласие на сравнение сохранено.</p>}
    {pending && <button onClick={() => void reconcile()}>Проверить квитанцию управления</button>}
    {observePending && <button onClick={() => void reconcileObservation()}>Проверить квитанцию показа</button>}
    {notice && <p role="status">{notice}</p>}
  </section>
}
