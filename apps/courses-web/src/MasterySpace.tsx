import { useEffect, useRef, useState } from 'react'
import { lessonCapabilities } from './lesson-capabilities'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'
import LessonSpace, { type SpaceOperation, type SpaceSelection, type SpaceState, type SpaceView, type SpaceWork } from './LessonSpace'
import CourseVoice from './CourseVoice'

type Ref = { id: string; version: string; kind: 'text' | 'ruler' | 'graph' }
type Address = { id: string; revision: number }
type Pending = { key: string; started: number; kind: 'open' | 'change' | 'work' }
type Props = {
  id: string; account: string; csrf: string; masteryVersion: number; resource: Ref; canSubmit: boolean
  fields: { id: string; label: string }[]
  voice?: {
    issue: () => Promise<D['VoiceGrant']>
    restore: () => Promise<{ draft: { id: string; callId: string; turnId: string; text: string; uncertain: boolean; purpose: string } | null }>
  }
  onHelp: (address: Address) => void
  onSubmit: (address: Address, workRevision: number) => Promise<void>
}

// Each resource is bound to one current action. Reopening resolves the saved
// instance and never asks the teacher to generate another resource.
export default function MasterySpace({ id, account, csrf, masteryVersion, resource, fields, voice, canSubmit, onHelp, onSubmit }: Props) {
  const storage = ['lesson-space', account, id, resource.id, resource.version].join(':')
  const pendingKey = storage + ':pending'
  const [space, setSpace] = useState<SpaceState>()
  const [instance, setInstance] = useState(() => sessionStorage.getItem(storage) || '')
  const [blocked, setBlocked] = useState(false)
  const [notice, tell] = useState('')
  const reported = useRef(new Set<string>())
  const live = useRef(true)
  const busy = useRef(false)
  const read = async (spaceId: string) => {
    const value = await learning('lessonSpaceView', { id, spaceId })
    if (live.current) setSpace(value as SpaceState)
  }
  async function reconcile() {
    const saved = sessionStorage.getItem(pendingKey)
    if (!saved) { setBlocked(false); return }
    const p: Pending = JSON.parse(saved)
    setBlocked(true)
    try {
      const r = await learning('operation', { key: p.key })
      if (!['confirmed', 'rejected'].includes(r.state)) {
        tell('Действие ещё проверяется. Проверьте статус повторно.')
        return
      }
      if (r.state === 'confirmed' && p.kind === 'open' && r.resourceId) {
        sessionStorage.setItem(storage, r.resourceId); setInstance(r.resourceId)
      }
      sessionStorage.removeItem(pendingKey); setBlocked(false)
      const spaceId = p.kind === 'open' ? r.resourceId : instance
      if (spaceId) await read(spaceId)
      tell(r.state === 'confirmed' ? 'Состояние сверено.' : 'Действие отклонено.')
    } catch {
      tell('Квитанция пока недоступна. Проверьте состояние перед новым действием.')
    }
  }
  useEffect(() => {
    live.current = true
    if (sessionStorage.getItem(pendingKey)) void reconcile()
    else if (instance) void read(instance).catch(() => tell('Поле недоступно для текущего занятия.'))
    return () => { live.current = false }
  }, [storage, instance])

  async function write(kind: Pending['kind'], fn: (key: string) => Promise<D['Receipt']>) {
    if (busy.current || sessionStorage.getItem(pendingKey)) throw Error('pending')
    const key = crypto.randomUUID()
    sessionStorage.setItem(pendingKey, JSON.stringify({ key, kind, started: Date.now() } satisfies Pending))
    busy.current = true; setBlocked(true); tell('')
    try {
      const r = await fn(key)
      if (r.state !== 'confirmed') { tell('Действие требует сверки.'); throw Error('pending') }
      if (kind === 'open' && r.resourceId) {
        sessionStorage.setItem(storage, r.resourceId); setInstance(r.resourceId)
      }
      sessionStorage.removeItem(pendingKey); setBlocked(false)
      const spaceId = kind === 'open' ? r.resourceId : instance
      if (spaceId) await read(spaceId)
    } catch (e) {
      if (e instanceof LearningFailure && e.status > 0) {
        sessionStorage.removeItem(pendingKey); setBlocked(false)
        if (instance) await read(instance).catch(() => {})
        tell(e.status === 409 ? 'Версия изменилась. Сверьте поле.' : 'Действие отклонено.')
      } else tell('Исход действия неизвестен. Проверьте квитанцию.')
      throw e
    } finally { busy.current = false }
  }
  async function open() {
    await write('open', key => learning('lessonSpaceOpen', { id }, {
      resourceId: resource.id, resourceVersion: resource.version,
      capabilities: { motion: lessonCapabilities().includes('motion.time') },
    }, { csrf, key, version: masteryVersion }))
  }
  async function releaseMissing() {
    const saved = sessionStorage.getItem(pendingKey)
    if (!saved) return
    const p: Pending = JSON.parse(saved)
    if (Date.now() - p.started < 90000) { tell('Подождите завершения исходного запроса.'); return }
    try {
      await learning('operation', { key: p.key }); await reconcile()
    } catch (e) {
      if (!(e instanceof LearningFailure) || e.status !== 404) return
      try {
        if (instance) await read(instance)
        else await learning('mastery', { id })
        sessionStorage.removeItem(pendingKey); setBlocked(false)
        tell('Исход не подтверждён. Сверьте текущее поле перед новым действием.')
      } catch { tell('Текущее состояние недоступно.') }
    }
  }
  function visible(view: SpaceView, revision: number, rowIds: string[], position: number | null, selection: SpaceSelection | null) {
    if (!instance) return
    const marker = JSON.stringify([instance, revision, view, rowIds])
    if (reported.current.has(marker)) return
    reported.current.add(marker)
    void learning('lessonSpaceObserve', { id, spaceId: instance }, { receipt: {
      kind: 'shown', view, position, selection, rowIds, mediaTime: null, speechOffset: null,
    } }, { csrf, version: revision, key: crypto.randomUUID() }).catch(() => {
      reported.current.delete(marker)
      tell('Показ поля не подтверждён. Проверьте состояние.')
    })
  }
  async function change(operation: SpaceOperation, revision: number) {
    await write('change', key => learning('lessonSpaceChange', { id, spaceId: instance }, { operation }, { csrf, key, version: revision }))
  }
  async function save(work: SpaceWork) {
    if (!space) return
    await write('work', key => learning('lessonSpaceWork', { id, spaceId: instance }, { work },
      { csrf, key, version: space.revision }))
  }
  async function submit(workRevision: number) {
    if (!space) return
    await onSubmit({ id: space.id, revision: space.revision }, workRevision)
  }
  return <section aria-label="Материал занятия">
    {!space && <button disabled={blocked} onClick={() => void open().catch(() => {})}>Открыть учебное поле</button>}
    {space && <LessonSpace state={space} fields={fields} canSubmit={canSubmit}
      renderVoice={voice && canSubmit ? (fieldId, accept) =>
        <CourseVoice key={fieldId} scope={[id, space.id, space.workRevision, fieldId].join(':')}
          speeches={[]} canRecord part={fieldId} issue={voice.issue} restore={voice.restore}
          onUse={(text, draft, edited) => {
            accept(text, { source: edited || draft.uncertain ? 'edited_transcript' : 'voice_transcript', transcriptId: draft.id })
          }}/> : undefined}
      onOperation={change} onVisible={visible}
      onSave={save} onSubmit={submit}
      onHelp={() => onHelp({ id: space.id, revision: space.revision })}/>}
    {notice && <p role="status">{notice}</p>}
    {blocked && <><button onClick={() => void reconcile()}>Проверить квитанцию поля</button>
      <button onClick={() => void releaseMissing()}>Завершить сверку поля</button></>}
  </section>
}
