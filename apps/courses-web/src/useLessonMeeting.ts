import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'

export function useLessonMeeting(id: string, account: string, csrf: string, generation: number | undefined,
  stateVersion: number | undefined, refreshMastery: () => Promise<void>) {
  const [meeting, setMeeting] = useState<D['LessonMeetingView']>()
  const [pending, setPending] = useState(false)
  const [notice, tell] = useState('')
  const [refresh, reload] = useState(0)
  const refreshCurrent = useRef(refreshMastery)
  refreshCurrent.current = refreshMastery
  const needsSync = useRef(false)
  const storage = ['lesson-meeting', account, id].join(':')
  useEffect(() => {
    if (!generation) return
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const key = sessionStorage.getItem(storage)
        if (live) setPending(!!key || needsSync.current)
        if (needsSync.current && !key) {
          await refreshCurrent.current()
          needsSync.current = false
        }
        if (key) {
          const r = await learning('operation', { key })
          if (['confirmed', 'rejected'].includes(r.state)) {
            if (r.state === 'confirmed') { await refreshCurrent.current(); needsSync.current = false }
            sessionStorage.removeItem(storage)
            if (live) tell(r.state === 'confirmed' ? '' : 'Действие отклонено.')
          } else {
            if (live) { tell('Проверяем состояние встречи.'); timer = setTimeout(load, 4000) }
            return
          }
        }
        const next = await learning('lessonMeetingView', { id })
        if (live) { setMeeting(next); setPending(false); tell('') }
      } catch {
        if (live) tell('Состояние встречи недоступно. Проверьте квитанцию перед продолжением.')
      }
    }
    void load()
    return () => { live = false; if (timer) clearTimeout(timer) }
  }, [id, generation, stateVersion, storage, refresh])

  async function transition(teacherId?: string) {
    if (!meeting || pending || !generation || sessionStorage.getItem(storage)) return
    if (teacherId && meeting.status !== 'closed') return
    setPending(true); tell('')
    try {
      const latest = await learning('lessonMeetingView', { id })
      if (latest.id !== meeting.id || latest.generation !== generation || latest.revision !== meeting.revision ||
          (teacherId && latest.status !== 'closed')) {
        await refreshCurrent.current()
        setMeeting(latest)
        tell('Встреча изменилась. Сверьте её состояние перед новым действием.')
        return
      }
      const key = crypto.randomUUID()
      sessionStorage.setItem(storage, key)
      needsSync.current = true
      const r = teacherId
        ? await learning('lessonMeetingChangeTeacher', { id }, { generation, meetingId: meeting.id, teacherId },
          { csrf, key, version: meeting.revision })
        : await learning(meeting.status === 'open' ? 'lessonMeetingClose' : 'lessonMeetingResume',
          { id }, { generation, meetingId: meeting.id }, { csrf, key, version: meeting.revision })
      if (r.state === 'confirmed') {
        await refreshCurrent.current()
        needsSync.current = false
        const next = await learning('lessonMeetingView', { id })
        setMeeting(next)
        sessionStorage.removeItem(storage)
      } else if (r.state === 'rejected') {
        sessionStorage.removeItem(storage)
        tell('Действие отклонено. Проверьте состояние встречи.')
      }
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storage)
      tell('Действие не подтверждено. Проверьте состояние встречи.')
    } finally { setPending(!!sessionStorage.getItem(storage) || needsSync.current) }
    reload(n => n + 1)
  }
  async function reconcile() {
    tell('')
    setPending(true)
    needsSync.current = true
    const key = sessionStorage.getItem(storage)
    if (key) {
      try { await learning('operation', { key }) }
      catch (e) {
        if (!(e instanceof LearningFailure && e.status === 404)) return
        // The meeting is read before clearing a missing receipt. A fresh
        // version is required for any subsequent explicit action.
        try {
          await refreshCurrent.current()
          needsSync.current = false
          const next = await learning('lessonMeetingView', { id })
          setMeeting(next)
          sessionStorage.removeItem(storage)
          setPending(false); tell('Исход не подтверждён. Сверьте состояние встречи.')
          return
        } catch { return }
      }
    } else {
      try { await refreshCurrent.current(); needsSync.current = false }
      catch { tell('Состояние занятия недоступно.'); return }
    }
    reload(n => n + 1)
  }
  return { meeting, pending, notice, transition, reconcile,
    available: meeting?.status === 'open' && meeting.generation === generation && !pending }
}
