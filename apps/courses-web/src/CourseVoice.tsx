import { useEffect, useRef, useState } from 'react'
import { LessonCall } from './lesson-call'
import type { LearningDTO as D } from '@persea/courses-contracts'

type Speech = { deliveryId: string; contentRev: string; text: string }
type Transcript = { id: string; callId: string; turnId: string; text: string; uncertain: boolean; purpose: string;
  suggestedText?: string | null; suggestedPartId?: string | null }
type Props = {
  scope: string
  speeches: Speech[]
  issue: () => Promise<D['VoiceGrant']>
  restore: () => Promise<{ draft: Transcript | null }>
  onUse: (text: string, draft: Transcript, edited: boolean) => void
  canRecord: boolean
  part?: string
}

// Each connection is disposable and bound to one server version. Recognition
// produces a draft, which the learner must review before putting it in a form.
export default function CourseVoice({ scope, speeches, issue, restore, onUse, canRecord, part }: Props) {
  const call = useRef<LessonCall | undefined>(undefined)
  const epoch = useRef(0)
  const [busy, setBusy] = useState(false)
  const [listening, setListening] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [notice, tell] = useState('')
  const [draft, setDraft] = useState<Transcript>()
  const [text, setText] = useState('')
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [device, setDevice] = useState('')
  const latest = useRef({ issue, restore })
  latest.current = { issue, restore }
  const close = () => {
    epoch.current++
    const connection = call.current
    call.current = undefined
    // Silence locally immediately. Give the ordered stop frame a chance to
    // reach the peer before closing the socket.
    const drained = connection?.revokeOutput()
    if (drained) void drained.finally(() => connection?.close())
    else connection?.close()
  }
  useEffect(() => {
    setBusy(false); setListening(false); setPlaying(false); setDraft(undefined); setText(''); tell('')
    setDevices([]); setDevice('')
    const stop = () => {
      close(); setBusy(false); setListening(false); setPlaying(false)
      tell('Голосовое соединение остановлено. Исход воспроизведения можно сверить после подключения.')
    }
    const hidden = () => { if (document.hidden) stop() }
    const deviceChanged = () => {
      setDevices([]); setDevice('')
      if (!call.current) return
      close(); setBusy(false); setListening(false); setPlaying(false)
      tell('Аудиоустройство изменилось. Подключите голос заново и проверьте журнал воспроизведения.')
    }
    const otherCall = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== scope && call.current) stop()
    }
    document.addEventListener('visibilitychange', hidden)
    navigator.mediaDevices?.addEventListener('devicechange', deviceChanged)
    window.addEventListener('course-voice-connect', otherCall)
    window.addEventListener('pagehide', stop)
    return () => {
      document.removeEventListener('visibilitychange', hidden)
      navigator.mediaDevices?.removeEventListener('devicechange', deviceChanged)
      window.removeEventListener('course-voice-connect', otherCall)
      window.removeEventListener('pagehide', stop)
      close()
    }
  }, [scope])

  async function recover(expected?: { callId: string; turnId: string }) {
    const current = epoch.current
    const saved = await latest.current.restore()
    if (current !== epoch.current) return
    if (saved.draft && expected &&
        (saved.draft.callId !== expected.callId || saved.draft.turnId !== expected.turnId)) {
      tell('Новая расшифровка ещё не подтверждена. Проверьте её позже.')
      return
    }
    if (saved.draft) { setDraft(saved.draft); setText(saved.draft.text) }
    else tell('Для этой версии расшифровок нет.')
  }
  async function connect() {
    if (call.current) return call.current
    window.dispatchEvent(new CustomEvent('course-voice-connect', { detail: scope }))
    const current = ++epoch.current
    let callId = ''
    const failed = () => {
      if (epoch.current !== current) return
      close(); setBusy(false); setListening(false); setPlaying(false)
      tell('Соединение потеряно. Исход воспроизведения неизвестен. Проверьте расшифровку или подключитесь заново.')
    }
    const connection = new LessonCall({
      input(event) {
        if (epoch.current !== current) return
        if (event.type === 'course.v1.start') tell('Слушаем. Сделайте паузу в конце фразы.')
        if (event.type === 'course.v1.final') {
          connection.mute(); setListening(false)
          if (event.decision.status !== 'review' || event.decision.intent === 'ignore' || !event.text.trim()) {
            tell('Фраза не распознана. Повторите или введите текст.')
            return
          }
          // Read only the server-owned draft. A transport frame alone is not
          // authority to insert a transcript into the learning conversation.
          tell('Проверьте расшифровку перед добавлением.')
          void recover({ callId, turnId: event.turnId }).catch(() => tell('Расшифровка недоступна. Проверьте её позже.'))
        }
      },
      playing(active) { if (epoch.current === current) setPlaying(active) },
      listening(active) { if (epoch.current === current) setListening(active) },
      failed,
    })
    call.current = connection
    try {
      const grant = await latest.current.issue()
      if (epoch.current !== current) return undefined
      callId = grant.callId
      if (new URL(grant.url).pathname !== '/course.v2') throw new Error('voice protocol')
      await connection.connect(grant)
      return epoch.current === current ? connection : undefined
    } catch { failed(); return undefined }
  }
  async function listen() {
    setBusy(true); tell('Подключаем микрофон…')
    const connection = await connect()
    try {
      if (connection) {
        await connection.listen(device || undefined)
        const available = await navigator.mediaDevices.enumerateDevices().catch(() => [])
        setDevices(available.filter(d => d.kind === 'audioinput' && d.deviceId))
        tell('Микрофон включён. Продиктуйте одну фразу.')
      }
    } catch { close(); setListening(false); tell('Микрофон недоступен. Можно ввести текст.') }
    finally { setBusy(false) }
  }
  async function speak(speech: Speech) {
    setBusy(true); tell('Подключаем озвучивание…')
    const connection = await connect()
    if (connection) { connection.speak(speech.deliveryId, 'auto', speech.contentRev); tell('Озвучивание включено.') }
    setBusy(false)
  }
  return <section aria-label="Голос занятия" className="lc-field">
    <details><summary>Голос и озвучивание</summary>
      <p>Речь обрабатывается локально. Расшифровка попадёт в форму только после вашего подтверждения.</p>
      {canRecord && devices.length > 0 && <label>Микрофон
        <select aria-label="Микрофон" value={device} disabled={busy} onChange={e => {
          close(); setListening(false); setPlaying(false); setDevice(e.target.value)
          tell('Микрофон выбран. Включите его для новой записи.')
        }}>
          <option value="">По умолчанию</option>
          {devices.filter(d => d.deviceId !== 'default').map((d, i) =>
            <option key={d.deviceId} value={d.deviceId}>{d.label || 'Микрофон ' + (i + 1)}</option>)}
        </select>
      </label>}
      {canRecord && (listening ? <button type="button" onClick={() => {
        call.current?.mute(); setListening(false); tell('Микрофон выключен.')
      }}>Выключить микрофон</button> : <button type="button" disabled={busy || !navigator.mediaDevices}
        onClick={() => void listen()}>Включить микрофон</button>)}
      {canRecord && <button type="button" disabled={busy} onClick={() =>
        void recover().catch(() => tell('Расшифровка недоступна.'))}>Вернуть расшифровку</button>}
      {speeches.map((s, i) => <button type="button" key={s.deliveryId} disabled={busy}
        className="lc-speech-fragment" onClick={() => void speak(s)}>
        Озвучить фрагмент {i + 1} · {s.text}
      </button>)}
      {playing && <button type="button" onClick={() => {
        call.current?.stop(); setPlaying(false); tell('Озвучивание остановлено.')
      }}>Остановить озвучивание</button>}
      {(playing || listening) && <button type="button" onClick={() => {
        close(); setListening(false); setPlaying(false); tell('Голосовое соединение остановлено.')
      }}>Остановить голос</button>}
      {draft && <div><label>Проверьте расшифровку {draft.uncertain && '· нужна проверка'}
        <textarea value={text} onChange={e => setText(e.target.value)}/></label>
        {draft.suggestedText && draft.suggestedPartId && draft.purpose === 'answer' &&
          (part === draft.suggestedPartId || part === 'criterion:' + draft.suggestedPartId) &&
          <p>Предложенное оформление выбранной части · {draft.suggestedText}{' '}
            <button type="button" onClick={() => setText(draft.suggestedText || draft.text)}>
              Использовать предложенное оформление
            </button>
          </p>}
        <button type="button" disabled={!text.trim()} onClick={() => {
          onUse(text, draft, text !== draft.text); setDraft(undefined); setText('')
          tell('Текст добавлен в форму. Проверьте его перед отправкой.')
        }}>Добавить в форму</button>
        <button type="button" onClick={() => { setDraft(undefined); tell('Текст не добавлен.') }}>Не добавлять</button>
      </div>}
      <p role="status">{notice}</p>
    </details>
  </section>
}
