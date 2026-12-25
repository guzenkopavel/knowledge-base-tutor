import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO } from '@persea/courses-contracts'
import { LessonCall } from './lesson-call'

type Props = {
  lesson: LearningDTO['Lesson']
  csrf: string
  onTranscript: (text: string, confirmed: boolean) => void
  onRefresh: () => void
}
type Draft = { text: string; uncertain: boolean; turnId: string }

export function LearningVoice({ lesson, csrf, onTranscript, onRefresh }: Props) {
  const call = useRef<LessonCall | undefined>(undefined)
  const active = useRef(0)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState<Draft>()
  const endpoint = '/v2/courses/enrollments/' + encodeURIComponent(lesson.enrollmentId) + '/voice'
  const close = () => {
    active.current++
    call.current?.close()
    call.current = undefined
  }
  useEffect(() => {
    setDraft(undefined)
    setBusy(false)
    setNotice('')
    const stop = () => {
      close()
      setBusy(false)
      setNotice('Микрофон выключен.')
    }
    const hidden = () => { if (document.hidden) stop() }
    document.addEventListener('visibilitychange', hidden)
    window.addEventListener('pagehide', stop)
    return () => {
      document.removeEventListener('visibilitychange', hidden)
      window.removeEventListener('pagehide', stop)
      close()
    }
  }, [endpoint, lesson.attemptId, lesson.version, lesson.generation, csrf])

  async function start(restore: boolean) {
    if (busy) return
    const current = ++active.current
    setBusy(true)
    setNotice(restore ? 'Ищем расшифровку…' : 'Подключаем микрофон…')
    const failed = () => {
      if (current !== active.current) return
      close()
      setBusy(false)
      setNotice('Диктовка недоступна. Можно ввести текст или повторить подключение.')
    }
    try {
      if (!restore) {
        call.current = new LessonCall({
          input(e) {
            if (current !== active.current) return
            if (e.type === 'course.v1.start') setNotice('Слушаем. Сделайте паузу в конце ответа.')
            if (e.type !== 'course.v1.final') return
            close()
            setBusy(false)
            if (e.decision.status !== 'review' || e.decision.intent === 'ignore' || !e.text.trim()) {
              setNotice('Не удалось разобрать фразу. Повторите или введите текст.')
              return
            }
            setDraft({text:e.text, uncertain:e.decision.intent === 'clarify', turnId:e.turnId})
            setNotice('Микрофон выключен.')
          },
          playing() {},
          listening(on) {
            if (on && current === active.current) setNotice('Микрофон включён. Продиктуйте одну фразу.')
          },
          failed,
        })
      }
      const params = {id:lesson.enrollmentId}
      if (restore) {
        const {draft: recovered} = await learning('voiceDraft', params)
        if (current !== active.current) return
        setDraft(recovered ?? undefined)
        setNotice(recovered ? '' : 'Нет расшифровки для этой версии работы.')
        setBusy(false)
        return
      }
      const data = await learning('voiceCall', params, {
        generation:lesson.generation, attemptId:lesson.attemptId, consent:true,
      }, {csrf, key:crypto.randomUUID(), version:lesson.version})
      if (current !== active.current) return
      const connection = call.current
      await connection?.connect(data)
      if (current === active.current) await connection?.listen()
    } catch (error) {
      if (current !== active.current) return
      failed()
      if (error instanceof LearningFailure && error.status === 409) onRefresh()
    }
  }

  if (!lesson.actions.includes('save')) return null
  return <section aria-label="Диктовка">
    <p>При включении микрофона речь обрабатывается локально. Сохраним текст без аудио.
      Перед сдачей вы сможете его исправить.</p>
    {busy ? <button type="button" onClick={() => { close(); setBusy(false); setNotice('Микрофон выключен.') }}>
      Остановить диктовку
    </button> : <>
      <button type="button" onClick={() => void start(false)}>Включить микрофон и продиктовать</button>
      <button type="button" onClick={() => void start(true)}>Вернуть расшифровку</button>
    </>}
    <p role="status">{notice}</p>
    {draft && !busy && <>
      <strong>{draft.uncertain ? 'Проверьте, верно ли распознана фраза' : 'Проверьте расшифровку'}</strong>
      <blockquote>{draft.text}</blockquote>
      <button type="button" onClick={() => {
        onTranscript(draft.text,true)
        setDraft(undefined)
        setNotice('Проверьте текст в черновике перед сдачей.')
      }}>Подтвердить и добавить в черновик</button>
      <button type="button" onClick={() => {setDraft(undefined); setNotice('Текст не добавлен.')}}>Не добавлять</button>
    </>}
  </section>
}
export default LearningVoice
