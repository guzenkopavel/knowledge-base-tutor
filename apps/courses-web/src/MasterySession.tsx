import { useEffect, useRef, useState, type SetStateAction } from 'react'
import { ArrowRight, ChevronLeft } from 'lucide-react'
import { learning, LearningFailure, type LearningDTO as D } from '@persea/courses-contracts'
import TutorText from './TutorText'
import PersonalChanges from './PersonalChanges'
import VisibleTutor from './VisibleTutor'
import CourseVoice from './CourseVoice'
import MasteryGraph from './MasteryGraph'
import MasterySpace from './MasterySpace'
import MasteryPresentation from './MasteryPresentation'
import { useLessonMeeting } from './useLessonMeeting'
import { lessonCapabilities } from './lesson-capabilities'
import { readMastery } from './mastery-read'
import MeetingReview, { MeetingHistory } from './MeetingReview'
import { ExplanationFeedback } from './ExplanationFeedback'
import MasteryTransferPanel from './MasteryTransferPanel'
import MeetingTeacherControl from './MeetingTeacherControl'

type View = D['MasteryView']
type Props = { id: string; title: string; csrf: string; account: string; teachers: D['Teacher'][]; changesSupported: boolean; home: () => void; openRecords: () => void }
type Fields = { text: string; answers: Record<string, string>; criterionAnswers: Record<string, string> }
function answerFormat(criterion: { id: string; unit?: string | null }) {
  if (criterion.id === 'stop') return criterion.unit
    ? 'Укажите начало и конец интервала в единицах поля.'
    : 'Укажите начало и конец интервала и единицу времени.'
  if (criterion.unit) return 'Введите значение в единицах поля.'
  if (['distance', 'displacement', 'endpoint', 'mean-speed', 'velocity'].includes(criterion.id))
    return 'Введите числовое значение и единицу измерения.'
  return ''
}
const fieldsOf = (draft?: View['draft']): Fields => ({
  text: draft?.text || '', answers: draft?.answers || {}, criterionAnswers: draft?.criterionAnswers || {},
})
const sameFields = (a: Fields, b: Fields) => a.text === b.text &&
  [...new Set([...Object.keys(a.answers), ...Object.keys(b.answers)])]
    .every(key => (a.answers[key] || '') === (b.answers[key] || '')) &&
  [...new Set([...Object.keys(a.criterionAnswers), ...Object.keys(b.criterionAnswers)])]
    .every(key => (a.criterionAnswers[key] || '') === (b.criterionAnswers[key] || ''))

// Writes are never retried implicitly. Resolve a lost response with its original key.
async function receipt(write: () => Promise<D['Receipt']>, key: string) {
  try {
    return await write()
  } catch (error) {
    if (error instanceof LearningFailure && error.code === 'unknown')
      return learning('operation', { key })
    throw error
  }
}

export default function MasterySession({ id, title, csrf, account, teachers, changesSupported, home, openRecords }: Props) {
  const [view, setView] = useState<View>()
  const viewSnapshot = useRef<View | undefined>(undefined)
  const readSequence = useRef(0)
  const appliedSequence = useRef(0)
  const [presentationsAvailable, setPresentationsAvailable] = useState(true)
  const [text, updateText] = useState('')
  const [answers, updateAnswers] = useState<Record<string, string>>({})
  const localFields = useRef<Fields>({ text: '', answers: {}, criterionAnswers: {} })
  const draftBase = useRef<{ revision: number; fields: Fields }>({ revision: 0, fields: localFields.current })
  const conflict = useRef(false)
  const [draftConflict, setDraftConflict] = useState(false)
  function setText(value: SetStateAction<string>) {
    const next = typeof value === 'function' ? value(localFields.current.text) : value
    localFields.current = { ...localFields.current, text: next }; updateText(next)
  }
  function setAnswers(value: SetStateAction<Record<string, string>>) {
    const next = typeof value === 'function' ? value(localFields.current.answers) : value
    localFields.current = { ...localFields.current, answers: next }; updateAnswers(next)
  }
  const [criterionAnswers, updateCriterionAnswers] = useState<Record<string, string>>({})
  function setCriterionAnswers(value: Record<string, string>) {
    localFields.current = { ...localFields.current, criterionAnswers: value }; updateCriterionAnswers(value)
  }
  function acceptDraft(next: View) {
    const fields = fieldsOf(next.draft)
    draftBase.current = { revision: next.draft?.revision || 0, fields }
    setText(fields.text); setAnswers(fields.answers); setCriterionAnswers(fields.criterionAnswers)
    setVoiceDraft(undefined); conflict.current = false; setDraftConflict(false)
  }
  function resolveDraft(keepLocal: boolean) {
    const next = viewSnapshot.current
    if (!next) return
    if (!keepLocal) acceptDraft(next)
    else {
      draftBase.current = { revision: next.draft?.revision || 0, fields: fieldsOf(next.draft) }
      conflict.current = false; setDraftConflict(false)
    }
    tell(keepLocal ? 'Локальный вариант сохранён в форме. Проверьте его перед отправкой.' : 'Загружен сохранённый вариант.')
  }
  const [voicePart, setVoicePart] = useState('')
  const [voiceDraft, setVoiceDraft] = useState<{
    id: string; text: string; part: string; uncertain: boolean; purpose: string
  }>()
  const [helpText, setHelpText] = useState('')
  const preferenceKey = ['mastery-diagnostic-preference', account, id].join(':')
  const [diagnosticPreference, setDiagnosticPreference] = useState(() => sessionStorage.getItem(preferenceKey) || '')
  function updateDiagnosticPreference(value: string) {
    setDiagnosticPreference(value)
    if (value) sessionStorage.setItem(preferenceKey, value)
    else sessionStorage.removeItem(preferenceKey)
  }
  const [helpAddress, setHelpAddress] = useState<{ id: string; revision: number } | null>(null)
  const helpPanel = useRef<HTMLDetailsElement>(null)
  const [voiceHelp, setVoiceHelp] = useState(false)
  const [busy, setBusy] = useState(false)
  const [blocked, block] = useState(false)
  const [notice, tell] = useState('')
  const [processing, setProcessing] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [revision, reload] = useState(0)
  const observing = useRef(new Set<string>())
  const current = useRef('')
  const deferredIdentity = useRef<{ generation: number; actionId: string | null; questionId: string } | null>(null)
  const polls = useRef(0)
  const unknownPolls = useRef(0)
  const storageKey = 'mastery-request:' + id
  const requestKindKey = storageKey + ':kind'
  function applyView(next: View) {
    const previous = viewSnapshot.current
    if (previous && (next.generation < previous.generation ||
      (next.generation === previous.generation && next.version < previous.version) ||
      (next.generation === previous.generation && next.version === previous.version &&
        next.actionId === previous.actionId && next.questionId === previous.questionId &&
        (next.draft?.revision || 0) < (previous.draft?.revision || 0)) ||
      (next.version === previous.version && next.presentations?.some(p =>
        previous.presentations?.some(old => old.id === p.id && old.revision > p.revision))))) return
    viewSnapshot.current = next
    const identity = [next.generation, next.actionId, next.questionId].join(':')
    const held = deferredIdentity.current
    if (next.questionDeferred && previous?.questionId &&
        previous.generation === next.generation && previous.actionId === next.actionId) {
      deferredIdentity.current = { generation: previous.generation, actionId: previous.actionId ?? null,
        questionId: previous.questionId }
    }
    const preserving = next.questionDeferred && deferredIdentity.current &&
      deferredIdentity.current.generation === next.generation &&
      deferredIdentity.current.actionId === (next.actionId ?? null)
    if (preserving) {
      // The question is temporarily withheld. Keep the local draft in memory
      // until the same authorized question returns.
      setView(next)
      return
    }
    if (held && (!next.questionDeferred || held.generation !== next.generation ||
        held.actionId !== (next.actionId ?? null))) deferredIdentity.current = null
    if (current.current !== identity) {
      acceptDraft(next)
    } else if ((next.draft?.revision || 0) !== draftBase.current.revision) {
      const remote = fieldsOf(next.draft)
      if (sameFields(localFields.current, remote)) {
        draftBase.current = { revision: next.draft?.revision || 0, fields: remote }
        conflict.current = false; setDraftConflict(false)
      } else if (sameFields(localFields.current, draftBase.current.fields)) {
        acceptDraft(next)
      } else if (sameFields(remote, draftBase.current.fields)) {
        // A transfer can advance the work revision without changing text.
        draftBase.current = { revision: next.draft?.revision || 0, fields: remote }
        conflict.current = false; setDraftConflict(false)
      } else {
        conflict.current = true; setDraftConflict(true)
      }
    }
    current.current = identity
    setView(next)
  }
  async function readFresh() {
    const sequence = ++readSequence.current
    try {
      const next = await readMastery(id)
      if (sequence < appliedSequence.current) {
        if (viewSnapshot.current) return viewSnapshot.current
        throw new LearningFailure('unavailable', 403)
      }
      appliedSequence.current = sequence
      applyView(next)
      return viewSnapshot.current || next
    } catch (error) {
      if (sequence < appliedSequence.current && viewSnapshot.current) return viewSnapshot.current
      if (error instanceof LearningFailure && [401, 403, 404].includes(error.status) &&
          sequence >= appliedSequence.current) {
        appliedSequence.current = sequence
        viewSnapshot.current = undefined
        deferredIdentity.current = null
        current.current = ''
        draftBase.current = { revision: 0, fields: { text: '', answers: {}, criterionAnswers: {} } }
        setText(''); setAnswers({}); setCriterionAnswers({}); setVoiceDraft(undefined)
        conflict.current = false; setDraftConflict(false); setView(undefined)
        block(true)
        tell('Доступ к занятию изменился. Локальный черновик очищен.')
      }
      throw error
    }
  }
  async function refreshMastery() {
    await readFresh()
    polls.current = 0
    reload(n => n + 1)
  }
  async function syncAfterWrite() {
    try {
      await readFresh()
      block(false)
      return true
    } catch {
      block(true)
      tell('Изменение сохранено. Обновите состояние перед следующим действием.')
      return false
    }
  }
  const meeting = useLessonMeeting(id, account, csrf, view?.generation, view?.version, refreshMastery)

  useEffect(() => { setHelpAddress(null) }, [view?.generation, view?.actionId])

  useEffect(() => {
    if (view?.lastAction?.purpose === 'diagnostic' && view.lastAction.status === 'confirmed' && view.questionId) {
      sessionStorage.removeItem(preferenceKey)
      setDiagnosticPreference('')
    }
  }, [preferenceKey, view?.lastAction?.purpose, view?.lastAction?.status, view?.questionId])

  // Other clients can change control while a question remains open. Recheck
  // access on return to the tab and periodically while a presentation is open.
  useEffect(() => {
    if (!view?.presentations?.length && !view?.questionId) return
    let live = true, fetching = false
    async function sync() {
      if (document.hidden || fetching) return
      fetching = true
      try {
        await readFresh()
        if (live) setPresentationsAvailable(true)
      } catch {
        if (live) setPresentationsAvailable(false)
      } finally { fetching = false }
    }
    const visibility = () => {
      if (document.hidden) setPresentationsAvailable(false)
      else void sync()
    }
    const timer = setInterval(() => void sync(), 8000)
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('focus', sync)
    return () => {
      live = false; clearInterval(timer)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('focus', sync)
    }
  }, [id, view?.generation, view?.actionId, view?.questionId, !!view?.presentations?.length])

  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    async function fetchView() {
      try {
        // A write may have reached the server before a reload or network loss.
        const key = sessionStorage.getItem(storageKey)
        if (live && key) block(true)
        if (key) {
          let r: D['Receipt']
          try { r = await learning('operation', { key }) } catch {
            if (live) setProcessing(false)
            const next = await readFresh().catch(() => undefined)
            if (live) tell('Квитанция пока недоступна. Проверьте статус повторно. Ответ не отправляется заново.')
            return
          }
          if (['queued', 'waiting'].includes(r.state)) {
            if (live) {
              setProcessing(true)
              tell('Действие принято. Ожидаем подтверждение.')
              if (++polls.current < 60) timer = setTimeout(fetchView, 2000)
              else tell('Обработка продолжается. Проверьте статус вручную.')
            }
            return
          }
          if (r.state === 'unknown') {
            const next = await readFresh().catch(() => undefined)
            if (live) {
              setProcessing(false)
              tell('Исход действия требует сверки. Повторная отправка заблокирована.')
              if (++unknownPolls.current < 30) timer = setTimeout(fetchView, 2000)
            }
            return
          }
          if (r.state === 'requires_review') {
            if (live) setProcessing(false)
            if (r.state === 'requires_review') {
              const next = await readFresh().catch(() => undefined)
              if (live && next) {
                if (next.recoverable) {
                  sessionStorage.removeItem(storageKey)
                  block(false)
                }
              }
            }
            if (live) tell('Исход действия требует сверки. Повторная отправка заблокирована.')
            return
          }
          const kind = sessionStorage.getItem(requestKindKey)
          sessionStorage.removeItem(storageKey)
          sessionStorage.removeItem(requestKindKey)
          unknownPolls.current = 0
          if (live) {
            block(false); setProcessing(false)
            if (r.state === 'confirmed') tell(old => old === 'Исход действия требует сверки. Повторная отправка заблокирована.' ? '' : old)
          }
          if (r.state !== 'confirmed' && live) tell(kind === 'example_task'
            ? 'Запрос задания отклонён. Показ и черновик сохранены.'
            : 'Действие не подтверждено. Сверьте состояние занятия.')
        }
        const next = await readFresh()
        if (!live) return
        if (!sessionStorage.getItem(storageKey)) block(false)
        if (['ready', 'waiting_input'].includes(next.status)) {
          setProcessing(false)
          tell(old => ['Действие принято. Ожидаем подтверждение.', 'Действие принято. Проверяем состояние занятия.',
            'Сдача принята. Проверяем состояние занятия.', 'Обработка продолжается. Проверьте статус вручную.',
            'Исход действия требует сверки. Повторная отправка заблокирована.'].includes(old) ? '' : old)
        }
        if (next.status === 'pending') {
          if (++polls.current < 120) timer = setTimeout(fetchView, 2000)
          else tell('Подготовка продолжается. Проверьте статус вручную.')
        }
      } catch (error) {
        if (live) {
          block(true)
          tell(error instanceof LearningFailure && [401, 403, 404].includes(error.status)
            ? 'Доступ к занятию изменился. Локальный черновик очищен.'
            : 'Занятие временно недоступно. Проверьте состояние перед повтором.')
        }
      }
    }
    void fetchView()
    return () => { live = false; if (timer) clearTimeout(timer) }
  }, [id, revision, storageKey])

  useEffect(() => {
    const key = 'mastery-wait:' + id
    if (!view && !processing) return
    if (!processing && view?.status !== 'pending') {
      sessionStorage.removeItem(key)
      setElapsed(0)
      return
    }
    const start = Number(sessionStorage.getItem(key)) || Date.now()
    sessionStorage.setItem(key, String(start))
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - start) / 1000)))
    tick()
    const timer = setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [id, processing, view?.status])

  function shown(fragmentId: string, from: number | null, to: number | null) {
    if (!meeting.available || !view?.actionId || !['ready', 'waiting_input'].includes(view.status)) return
    if (view.delivery.some(d => d.actionId === view.actionId && d.fragmentId === fragmentId &&
      d.kind === 'shown' && d.channel === 'web' && d.from === from && d.to === to)) return
    const marker = JSON.stringify([view.generation, view.actionId, fragmentId, from, to])
    if (observing.current.has(marker)) return
    observing.current.add(marker)
    void (async () => {
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(marker))
      const deliveryId = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
      const key = crypto.randomUUID()
      await receipt(() => learning('masteryObserve', { id }, {
        generation: view.generation, actionId: view.actionId!, deliveryId,
        sequence: 0, channel: 'web', kind: 'shown', fragmentId, from, to,
      }, { csrf, version: view.version, key }), key)
    })().catch(() => tell('Показ фрагмента не подтверждён. Проверьте состояние занятия.'))
  }

  async function send(save = false, help = false, textAnswer = false) {
    if (!view || busy || sessionStorage.getItem(storageKey)) return
    if (help && !canAskHelp) return
    if (textAnswer && (!view.canAnswerText || view.questionId || !text.trim())) return
    if (!help && conflict.current) {
      tell('Сначала выберите версию черновика.'); return
    }
    const savedWork = !!view.draft && (!!view.draft.transfers?.length ||
      !!Object.keys(view.draft.origins || {}).length)
    const unchanged = sameFields(localFields.current, draftBase.current.fields)
    if (!save && !help && savedWork && !unchanged) {
      tell('Сохраните изменения черновика перед сдачей работы.'); return
    }
    const partValue = (part: string) => part.startsWith('criterion:')
      ? criterionAnswers[part.slice('criterion:'.length)] : part === 'answer' ? text : answers[part]
    const baseValue = (part: string) => part.startsWith('criterion:')
      ? draftBase.current.fields.criterionAnswers[part.slice('criterion:'.length)]
      : part === 'answer' ? draftBase.current.fields.text : draftBase.current.fields.answers[part]
    if (!save && !help && (view.parts.length || (view.assessmentCriteria?.length || 0) > 1) &&
        voiceDraft?.purpose === 'answer' && voiceDraft.part && partValue(voiceDraft.part)?.trim()) {
      tell('Сохраните продиктованную часть в черновике перед сдачей.'); return
    }
    const changedOrigins = Object.entries(view.draft?.origins || {}).filter(([part]) => {
      const value = partValue(part)
      const before = baseValue(part)
      return !!value?.trim() && value !== before
    })
    if (save && changedOrigins.length > 1) {
      tell('Сохраните правки продиктованных частей по одной.'); return
    }
    if (!save && !help && view.questionId && view.presentations?.some(p => p.status !== 'shown')) {
      tell('Сначала откройте необходимые части представления.')
      return
    }
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key)
    setBusy(true); tell('')
    try {
      const values = Object.fromEntries(Object.entries(answers).filter(([, value]) => value.trim()))
      const criterionValues = Object.fromEntries(Object.entries(criterionAnswers).filter(([, value]) => value.trim()))
      const purpose = help ? 'help' : textAnswer ? 'text_answer' : view.questionId ? 'answer'
        : view.canAnswerText ? 'message' : view.status === 'waiting_input' && view.actionId ? 'reply' : 'message'
      const activeVoice = voiceDraft?.purpose === purpose &&
        (help || !voiceDraft.part || !!partValue(voiceDraft.part)) ? voiceDraft : undefined
      const editedOrigin = save && changedOrigins.length ? changedOrigins[0] : undefined
      if (editedOrigin && activeVoice && (activeVoice.part || 'answer') !== editedOrigin[0]) {
        sessionStorage.removeItem(storageKey)
        tell('Сохраните правки продиктованных частей по одной.')
        return
      }
      const usedVoice = editedOrigin ? {
        id: editedOrigin[1].transcriptId, text: '', part: editedOrigin[0] === 'answer' ? '' : editedOrigin[0],
        uncertain: true, purpose: 'answer',
      } : activeVoice
      const submittedText = help ? helpText : view.parts.length ? '' : text
      const voiceValue = usedVoice?.part ? partValue(usedVoice.part) : submittedText
      const source = usedVoice ? (!usedVoice.uncertain && voiceValue === usedVoice.text
        ? 'voice_transcript' : 'edited_transcript') : 'text'
      const useDraft = !help && !save && !!view.questionId && savedWork && unchanged
      const r = await receipt(() => save && view.actionId && view.questionId
        ? learning('masteryDraft', { id }, {
          generation: view.generation, actionId: view.actionId, questionId: view.questionId,
          baseRevision: view.draft?.revision || 0, text: view.parts.length ? '' : text, answers: values,
          criterionAnswers: criterionValues,
          source: usedVoice ? source : 'text',
          transcriptId: usedVoice?.id || null,
          sourcePartId: usedVoice ? usedVoice.part || 'answer' : null,
          transfer: null,
        }, { csrf, version: view.version, key })
        : learning('masteryTurn', { id }, {
        generation: view.generation, actionId: view.actionId,
        purpose, questionId: view.questionId ?? null, text: useDraft ? '' : submittedText,
        useDraft,
        baseRevision: !help && view.questionId ? (view.draft?.revision || 0) : null,
        answers: !help && !useDraft && view.parts.length ? values : {},
        criterionParts: null, criterionAnswers: !help && !useDraft && purpose === 'answer' ? criterionValues : {},
        source: useDraft ? 'text' : source, transcriptId: useDraft ? null : usedVoice?.id || null,
        lessonSpace: help ? helpAddress : null,
        toolCapabilities: lessonCapabilities(),
      }, { csrf, version: view.version, key }), key)
      if (['confirmed', 'rejected'].includes(r.state)) sessionStorage.removeItem(storageKey)
      if (save && r.state === 'confirmed') {
        setVoiceDraft(undefined)
        if (!await syncAfterWrite()) return
      }
      if (!['confirmed', 'rejected'].includes(r.state)) block(true)
      if (!save && ['queued', 'waiting', 'confirmed'].includes(r.state)) {
        if (help) { setHelpText(''); setVoiceHelp(false); setHelpAddress(null) }
        else { setText(''); setAnswers({}); setCriterionAnswers({}) }
        setVoiceDraft(undefined)
      }
      if (r.state === 'rejected') tell('Действие отклонено. Сверьте состояние занятия.')
      else if (['unknown', 'requires_review'].includes(r.state)) tell('Исход требует сверки. Повторная отправка заблокирована.')
      else tell(save && r.state === 'confirmed' ? 'Черновик сохранён.' : 'Действие принято. Проверяем состояние занятия.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Ответ не подтверждён. Обновите состояние перед повтором.')
    } finally { polls.current = 0; setBusy(false); reload(n => n + 1) }
  }

  async function transferDraft(transfer?: D['PresentationTransfer'], remove?: string) {
    if (!view?.actionId || !view.questionId || busy || conflict.current || sessionStorage.getItem(storageKey)) throw Error('pending')
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key); setBusy(true); tell('')
    try {
      const r = await receipt(() => learning('masteryDraft', { id }, {
        generation: view.generation, actionId: view.actionId!, questionId: view.questionId!,
        baseRevision: view.draft?.revision || 0, text: '', answers: {},
        transfer: transfer || null, removeTransfers: remove ? [remove] : [],
        source: 'text', transcriptId: null, sourcePartId: null,
      }, { csrf, version: view.version, key }), key)
      if (r.state !== 'confirmed') { tell('Перенос требует сверки.'); throw Error('pending') }
      sessionStorage.removeItem(storageKey)
      if (!await syncAfterWrite()) return
      tell(remove ? 'Отметка удалена из черновика.' : 'Выбор добавлен в черновик. Проверьте его перед сдачей.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Изменение черновика не подтверждено. Проверьте состояние.')
      throw error
    } finally { setBusy(false); polls.current = 0; reload(n => n + 1) }
  }

  async function startDiagnostic() {
    if (!view?.canStartDiagnostic || busy || sessionStorage.getItem(storageKey)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key); setBusy(true); tell('')
    try {
      const r = await receipt(() => learning('masteryTurn', { id }, {
        generation: view.generation, actionId: view.actionId, questionId: null,
        purpose: 'diagnostic', text: diagnosticPreference.trim(), answers: {}, criterionParts: null, baseRevision: null, useDraft: false, source: 'text',
        transcriptId: null, lessonSpace: null, toolCapabilities: lessonCapabilities(),
      }, { csrf, version: view.version, key }), key)
      if (['confirmed', 'rejected'].includes(r.state)) sessionStorage.removeItem(storageKey)
      tell(r.state === 'rejected' ? 'Диагностика не началась. Проверьте состояние.'
        : 'Запрос диагностики принят. Проверяем состояние занятия.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Начало диагностики не подтверждено. Проверьте состояние.')
    } finally { setBusy(false); polls.current = 0; reload(n => n + 1) }
  }

  async function requestExampleTask(address: { id: string; revision: number }) {
    if (!view?.actionId || view.questionId || busy || conflict.current || sessionStorage.getItem(storageKey)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key)
    sessionStorage.setItem(requestKindKey, 'example_task')
    setBusy(true); tell('')
    try {
      const r = await receipt(() => learning('masteryTurn', { id }, {
        generation: view.generation, actionId: view.actionId, questionId: null,
        purpose: 'example_task', text: '', answers: {}, criterionParts: null, baseRevision: null, useDraft: false,
        source: 'text', transcriptId: null, lessonSpace: address, toolCapabilities: lessonCapabilities(),
      }, { csrf, version: view.version, key }), key)
      if (['confirmed', 'rejected'].includes(r.state)) {
        sessionStorage.removeItem(storageKey); sessionStorage.removeItem(requestKindKey)
      }
      tell(r.state === 'rejected' ? 'Запрос задания отклонён. Проверьте состояние занятия.'
        : ['unknown', 'requires_review'].includes(r.state) ? 'Исход требует сверки. Повторная отправка заблокирована.'
        : 'Запрос задания принят. Проверяем состояние занятия.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) {
        sessionStorage.removeItem(storageKey); sessionStorage.removeItem(requestKindKey)
      }
      tell('Запрос задания не подтверждён. Проверьте состояние занятия.')
    } finally { setBusy(false); polls.current = 0; reload(n => n + 1) }
  }

  async function recover(restart = false) {
    if (!view || busy || blocked) return
    if (restart && !('canRestartRejectedAnswer' in view && view.canRestartRejectedAnswer === true)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key)
    setBusy(true)
    try {
      await receipt(() => learning('masteryRecover', { id }, {
        generation: view.generation, restart,
      },
        { csrf, version: view.version, key }), key)
      tell(restart ? 'Запрошено новое занятие с сохранением черновика.' : 'Сверяем состояние преподавателя.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Сверка пока недоступна. Проверьте статус занятия.')
    } finally { polls.current = 0; setBusy(false); reload(n => n + 1) }
  }

  async function decideTraining(decision: 'accept' | 'decline') {
    const consent = view?.trainingConsent
    if (!view || !consent || (consent.status !== 'available' &&
        !(consent.status === 'declined' && decision === 'accept')) || !meeting.available ||
        busy || sessionStorage.getItem(storageKey)) return
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key)
    setBusy(true); tell('')
    try {
      const r = await receipt(() => learning('masteryTrainingConsent', { id }, {
        generation: consent.generation, actionId: consent.actionId, decision,
      }, { csrf, version: consent.version, key }), key)
      if (['confirmed', 'rejected'].includes(r.state)) sessionStorage.removeItem(storageKey)
      tell(r.state === 'rejected' ? 'Выбор отклонён. Проверьте состояние занятия.'
        : r.state === 'confirmed' ? 'Выбор сохранён.' : 'Проверяем сохранение выбора.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Выбор не подтверждён. Проверьте состояние занятия.')
    } finally { setBusy(false); polls.current = 0; reload(n => n + 1) }
  }

  async function submitSpace(address: { id: string; revision: number }, workRevision: number) {
    if (!view?.actionId || !view.questionId || !meeting.available || sessionStorage.getItem(storageKey))
      throw Error('Занятие изменилось')
    const key = crypto.randomUUID()
    sessionStorage.setItem(storageKey, key)
    setBusy(true); tell('')
    try {
      const r = await receipt(() => learning('lessonSpaceSubmit', { id, spaceId: address.id }, {
        workRevision, generation: view.generation, actionId: view.actionId!, questionId: view.questionId!,
        baseRevision: view.draft?.revision || 0, source: 'text', transcriptId: null, criterionParts: null,
        toolCapabilities: lessonCapabilities(),
      }, { csrf, version: address.revision, key }), key)
      if (['confirmed', 'rejected'].includes(r.state)) sessionStorage.removeItem(storageKey)
      if (r.state === 'rejected') tell('Сдача отклонена. Сверьте состояние занятия.')
      else if (['unknown', 'requires_review'].includes(r.state)) tell('Исход сдачи требует сверки. Повторная отправка заблокирована.')
      else tell('Сдача принята. Проверяем состояние занятия.')
    } catch (error) {
      if (error instanceof LearningFailure && error.status > 0) sessionStorage.removeItem(storageKey)
      tell('Сдача не подтверждена. Проверьте состояние занятия.')
      throw error
    } finally { setBusy(false); polls.current = 0; reload(n => n + 1) }
  }

  const writable = view && meeting.available && !blocked && ['ready', 'waiting_input'].includes(view.status)
  const canAskHelp = !!view && 'canAskHelp' in view && view.canAskHelp === true
  const canSend = !!view?.draft?.transfers?.length || Object.values(criterionAnswers).some(value => !!value.trim()) ||
    (view?.parts.length ? view.parts.some(p => answers[p.id]?.trim()) : !!text.trim())
  const criteria = view?.assessmentCriteria || []
  const unconfirmedAnswer = view?.status === 'requires_review' &&
    view.lastAction?.purpose === 'answer' && view.lastAction.status === 'review'
  const voiceFields = criteria.length > 1
    ? criteria.map(c => ({ id: 'criterion:' + c.id, label: c.title }))
    : (view?.parts || []).filter(p => p.allowFreeText).map(p => ({ id: p.id, label: p.prompt }))
  const selectedVoiceField = voiceFields.find(p => p.id === voicePart)?.id || voiceFields[0]?.id || ''
  // A dependent question must remain hidden until the actual presentation
  // has a confirmed receipt. The surface itself remains usable to obtain it.
  const awaitingPresentation = view?.questionDeferred === true ||
    (!!view?.questionId && !!view.presentations?.some(p => p.status !== 'shown'))
  const rawMessages = view?.messages || []
  const messages = rawMessages.filter((m, index) => {
    if (awaitingPresentation && m.role === 'teacher' &&
        (m.actionId === view?.actionId || m.id === view?.actionId || m.id === view?.questionId)) return false
    const previous = rawMessages[index - 1]
    const text = m.text.trim()
    return !(text && m.role === 'teacher' && previous?.role === 'teacher' &&
      (previous.actionId === m.actionId || m.actionId === view?.actionId) &&
      previous.text.trimEnd().endsWith(text))
  })
  const promptInMessage = !!view?.prompt && messages.some(m => m.role === 'teacher' &&
    m.actionId === view.actionId && (m.text.trim() === view.prompt.trim() || m.text.trimEnd().endsWith(view.prompt.trim())))
  if (view?.status === 'frozen') return <>
    <div className="lc-row"><button onClick={home}><ChevronLeft/>К курсам</button></div>
    <h1>{title}</h1>
    <p role="status">Запись занятия приостановлена на время переноса исполнителя.</p>
    {view.canTransfer && <MasteryTransferPanel key={'transfer:' + account + ':' + id}
      {...{ id, account, csrf }} refresh={refreshMastery}/>}
    <button onClick={() => { polls.current = 0; reload(n => n + 1) }}>Проверить статус занятия</button>
  </>
  return <>
    <div className="lc-row"><button onClick={home}><ChevronLeft/>К курсам</button><small>Занятие с преподавателем</small></div>
    <h1>{title}</h1>
    {meeting.meeting && <button disabled={meeting.pending} onClick={() => void meeting.transition()}>
      {meeting.meeting.status === 'open' ? 'Закрыть встречу' : 'Возобновить встречу'}</button>}
    {meeting.notice && <p role="status">{meeting.notice} <button onClick={() => void meeting.reconcile()}>Проверить встречу</button></p>}
    {meeting.meeting?.status === 'closed' && <p role="status">Встреча закрыта. История и сохранённая работа доступны.</p>}
    {meeting.meeting?.status === 'closed' && teachers.length > 0 && <MeetingTeacherControl key={meeting.meeting.id + ':' + meeting.meeting.revision}
      id={id} teachers={teachers} pending={meeting.pending} onChange={teacher => meeting.transition(teacher)}/>}
    {meeting.meeting?.status === 'closed' &&
      <MeetingReview key={meeting.meeting.id} {...{ id, csrf }} meetingId={meeting.meeting.id} onRecords={openRecords}/>}
    {meeting.meeting && <MeetingHistory key={id} {...{ id, csrf }} currentId={meeting.meeting.id} onRecords={openRecords}/>}
    <ExplanationFeedback key={account + ':' + id} {...{ id, account, csrf }} refresh={refreshMastery}/>
    {view?.canTransfer === true &&
      <MasteryTransferPanel key={'transfer:' + account + ':' + id} {...{ id, account, csrf }} refresh={refreshMastery}/>}
    {notice && <p role="status" className="lc-alert">{notice}</p>}
    {view?.diagnosticNotice && <p role="status" className="lc-alert">{view.diagnosticNotice}</p>}
    {view?.lastAction && ['rejected', 'review'].includes(view.lastAction.status) &&
      <p role="status" className="lc-alert">
        {unconfirmedAnswer ? 'Ответ получен, оценка пока не подтверждена. Повторная сдача заблокирована.'
          : view.lastAction.status === 'review' ? 'Исход последнего действия требует сверки.'
          : view.lastAction.purpose === 'example_task' ? 'Не удалось выполнить запрос задания по примеру.'
          : view.lastAction.purpose === 'diagnostic' ? 'Не удалось начать диагностику.' : 'Последнее действие не выполнено.'}
        {view.lastAction.status !== 'review' && (' ' + (view.lastAction.reason === 'not_started'
          ? 'Запрос не начался.' : view.lastAction.reason === 'native_failed_unchanged'
            ? 'Преподаватель не завершил запрос. Состояние занятия сохранено.'
            : 'Причина в сохранённой записи отсутствует.'))}
        {view.lastAction.purpose === 'diagnostic' && view.lastAction.status === 'rejected' && view.canStartDiagnostic &&
          ' Введённая тема сохранена. Измените её или начните диагностику снова вручную.'}
      </p>}
    <article className="lc-mastery" aria-busy={busy || view?.status === 'pending'}>
      <small>Учебный диалог</small>
      {!view && <p role="status">Загружаем занятие…</p>}
      {messages.map(m => <div className="lc-prompt" key={m.id}>
        <small>{m.role === 'teacher' ? 'Преподаватель' : 'Вы'}</small>
        {m.role === 'teacher' && m.actionId === view?.actionId && view?.actionId &&
          (view.status === 'waiting_input' || !!view.questionId)
          ? <VisibleTutor text={m.text} onVisible={meeting.available ? (from, to) => shown(m.id, from, to) : undefined}/>
          : <TutorText text={m.text}/>}
      </div>)}
      {!awaitingPresentation && view?.prompt && !promptInMessage && view.prompt !== messages.at(-1)?.text && <div className="lc-current-prompt">
        <VisibleTutor text={view.prompt} onVisible={meeting.available && view.actionId &&
          (view.status === 'waiting_input' || !!view.questionId)
          ? (from, to) => shown(view.questionId || view.actionId!, from, to) : undefined}/>
      </div>}
      {!view?.lessonResources?.length && view?.visuals?.map(visual => <MasteryGraph key={visual.id} visual={visual}
        onVisible={() => shown(visual.id, null, null)}/>)}
      {writable && !presentationsAvailable && !!view.presentations?.length &&
        <p role="status">Представление временно недоступно. Проверяем доступ и состояние.</p>}
      {awaitingPresentation && <p role="status">Сначала откройте необходимые части представления. Задание появится после подтверждения показа.</p>}
      {writable && !!view.actionId && !view.questionId && view.presentations?.length === 0 &&
        <p role="status">На экране нет открытого учебного представления.</p>}
      {writable && presentationsAvailable && view.presentations?.map(p => <MasteryPresentation
        key={p.id} id={id} account={account} csrf={csrf} generation={view.generation}
        version={view.version} presentation={p} refresh={async () => { await readFresh() }}
        transferFields={!view.questionId ? [] : (view.assessmentCriteria?.length || 0) > 1
          ? criteria.map(c => ({ id: 'criterion:' + c.id, label: c.title }))
          : view.parts.length
          ? view.parts.map((part, i) => ({ id: part.id, label: 'Часть ' + (i + 1) + ' · ' + part.prompt }))
          : [{ id: 'answer', label: 'Мой ответ' }]}
        onTransfer={transferDraft}
        onHelp={address => {
          setHelpAddress(address)
          if (helpPanel.current) helpPanel.current.open = true
          requestAnimationFrame(() => helpPanel.current?.querySelector('textarea')?.focus())
        }}/>)}
      {writable && !awaitingPresentation && presentationsAvailable && !view.questionId && view.presentations
        ?.filter(p => p.canRequestExampleTask)
        .map(p => <button key={'example:' + p.id} type="button" disabled={busy || draftConflict}
          onClick={() => void requestExampleTask({ id: p.id, revision: p.revision })}>
          Задание по примеру с полем для ответа
        </button>)}
      {writable && view.actionId && view.lessonResources?.map(resource =>
        <MasterySpace key={[view.actionId, resource.id, resource.version].join(':')} id={id} account={account}
          csrf={csrf} masteryVersion={view.version} resource={resource}
          canSubmit={!!view.questionId && presentationsAvailable && !view.presentations?.some(p => p.status !== 'shown')}
          fields={(view.assessmentCriteria?.length || 0) > 1
            ? criteria.map(c => ({ id: 'criterion:' + c.id, label: c.title }))
            : view.parts.length ? view.parts.map(p => ({ id: p.id, label: p.prompt })) : [{ id: 'answer', label: 'Мой ответ' }]}
          voice={view.questionId ? {
            issue: () => learning('masteryVoiceCall', { id }, {
              generation: view.generation, actionId: view.actionId, questionId: view.questionId,
              purpose: 'answer', consent: true,
            }, { csrf, version: view.version, key: crypto.randomUUID() }),
            restore: () => learning('masteryVoiceDraft', { id }),
          } : undefined}
          onSubmit={submitSpace} onHelp={address => {
            setHelpAddress(address)
            if (helpPanel.current) helpPanel.current.open = true
            requestAnimationFrame(() => helpPanel.current?.querySelector('textarea')?.focus())
          }}/>)}
      {(view?.status === 'pending' || processing) && <p role="status">
        Преподаватель готовит следующий шаг{elapsed > 0 ? ' · ' + elapsed + ' с' : '…'}.
        Можно вернуться к курсам и открыть занятие позже.
      </p>}
      {view && !unconfirmedAnswer && ['unknown', 'rejected', 'requires_review'].includes(view.status) &&
        <p role="alert">Продолжение приостановлено. Проверьте состояние занятия.</p>}
      {unconfirmedAnswer && <section className="lc-alert" aria-label="Сверка полученного ответа">
        {view.draft && <details><summary>Полученная работа · версия {view.draft.revision}</summary>
          {view.draft.text && <p>{view.draft.text}</p>}
          {Object.entries(view.draft.criterionAnswers || {}).map(([key, value]) =>
            <p key={key}>{criteria.find(c => c.id === key)?.title || 'Критерий'} · {value}</p>)}
          {view.draft.transfers?.map(t => <p key={t.id}>{t.label}</p>)}
        </details>}
        <button type="button" disabled={busy || blocked} onClick={() => void recover()}>Сверить результат</button>
        {'canRestartRejectedAnswer' in view && view.canRestartRejectedAnswer === true && <>
          <p>Предыдущий ответ отклонён преподавателем. Новое занятие сохранит прежний черновик для просмотра.</p>
          <button type="button" disabled={busy || blocked} onClick={() => void recover(true)}>
            Открыть новое занятие с сохранением черновика
          </button>
        </>}
      </section>}
      {!!view?.blockedGoals?.length && <section className="lc-alert" aria-label="Недоступные учебные цели">
        <strong>Часть учебных целей сейчас недоступна</strong>
        <ul>{view.blockedGoals.map((goal, index) => <li key={index}>{goal}</li>)}</ul>
      </section>}
      {(view?.status === 'rejected' || (view?.questionId &&
        ['ready', 'waiting_input'].includes(view.status) && view.lastAction?.status === 'rejected' &&
        view.lastAction.reason === 'not_started' && !view.presentations?.length)) &&
        !blocked && <button onClick={() => void recover()}>Сверить журнал занятия</button>}
      {view?.status === 'unknown' && view.version === 0 && !view.actionId && !blocked &&
        <button onClick={() => void recover()}>Проверить и повторить подготовку</button>}
      {view?.recoverable && !blocked && <button onClick={() => void recover()}>Открыть чистое занятие</button>}
      {view?.canReconcilePresentation && !blocked && <button disabled={busy}
        onClick={() => void recover()}>Восстановить показ</button>}
      {view?.recoveryDraft && <details><summary>Предыдущий черновик · версия {view.recoveryDraft.revision}</summary>
        {view.recoveryDraft.text && <p>{view.recoveryDraft.text}</p>}
        {Object.entries(view.recoveryDraft.answers).map(([key, value], index) =>
          <p key={key}>Часть {index + 1} · {value}</p>)}
      </details>}
      {writable && view.trainingConsent?.status === 'available' && <section aria-label="Выбор практики">
        <h3>Перейти к практике?</h3>
        <p>При переходе к практике эта работа потеряет статус самостоятельной.
          Для зачёта потребуется новая самостоятельная проба.</p>
        <button type="button" disabled={busy} onClick={() => void decideTraining('accept')}>Согласиться на практику</button>
        <button type="button" disabled={busy} onClick={() => void decideTraining('decline')}>Пока отказаться</button>
      </section>}
      {writable && !awaitingPresentation && view.canStartDiagnostic && <section aria-label="Самостоятельная диагностика">
        <p>Можно запросить самостоятельную диагностическую задачу у преподавателя.</p>
        <label>Тема диагностики (необязательно)
          <input value={diagnosticPreference} maxLength={1000}
          onChange={e => updateDiagnosticPreference(e.target.value)}/>
        </label>
        <small>Преподаватель выберет из доступных самостоятельных задач.</small>
        <button type="button" disabled={busy} onClick={() => void startDiagnostic()}>Начать диагностику</button>
      </section>}
      {view?.trainingConsent?.status === 'declined' && <p role="status">Предложение практики отклонено.
        {writable && <button type="button" disabled={busy} onClick={() => void decideTraining('accept')}>
          Согласиться на практику
        </button>}
      </p>}
      {writable && !awaitingPresentation && <form onSubmit={e => { e.preventDefault(); void send() }}>
        {draftConflict && <section role="alert" className="lc-alert">
          <h3>Черновик изменён в другом окне</h3>
          <p>В форме остались ваши изменения. Сравните их с сохранённой версией {view.draft?.revision || 0}.</p>
          <details><summary>Сохранённый вариант</summary>
            {view.draft?.text && <p>{view.draft.text}</p>}
            {Object.entries(view.draft?.answers || {}).map(([key, value]) =>
              <p key={key}>Часть {view.parts.findIndex(p => p.id === key) + 1} · {value}</p>)}
            {Object.entries(view.draft?.criterionAnswers || {}).map(([key, value]) =>
              <p key={key}>{view.assessmentCriteria?.find(c => c.id === key)?.title || 'Критерий'} · {value}</p>)}
            {!view.draft?.text && !Object.values(view.draft?.answers || {}).some(Boolean) &&
              !Object.values(view.draft?.criterionAnswers || {}).some(Boolean) && <p>Пустой ответ</p>}
          </details>
          <button type="button" onClick={() => resolveDraft(false)}>Загрузить сохранённый вариант</button>
          <button type="button" onClick={() => resolveDraft(true)}>Оставить мой вариант</button>
        </section>}
        {!!view.draft?.transfers?.length && <section aria-label="Выбранные участки работы">
          <h3>Добавлено из представления</h3>
          {view.draft.transfers.map(t => <p key={t.id}>
            {t.label} · {t.partId.startsWith('criterion:')
              ? view.assessmentCriteria?.find(c => 'criterion:' + c.id === t.partId)?.title || 'Критерий'
              : view.parts.findIndex(p => p.id === t.partId) >= 0
              ? 'Часть ' + (view.parts.findIndex(p => p.id === t.partId) + 1) : 'Мой ответ'}
            {' '}<button type="button" disabled={busy} onClick={() => void transferDraft(undefined, t.id).catch(() => {})}>
              Удалить отметку</button>
          </p>)}
        </section>}
        {(view.assessmentCriteria?.length || 0) > 1 ? <fieldset className="lc-field">
          <legend>Самостоятельная работа</legend>
          <p>Ответьте на доступные вам части. Пропущенные критерии останутся без подтверждения.</p>
          {view.parts.map((part, index) => <div key={part.id}><small>Часть {index + 1}</small>
            <VisibleTutor text={part.prompt} onVisible={view.questionId ? (from, to) => shown(part.id, from, to) : undefined}/>
          </div>)}
          {criteria.map(criterion => <div className="lc-field" key={criterion.id}>
            <label>{criterion.title}{criterion.unit && <> · единица {criterion.unit}</>}
              <textarea aria-describedby={answerFormat(criterion) ? 'format-' + criterion.id : undefined}
                value={criterionAnswers[criterion.id] || ''} onChange={e =>
                  setCriterionAnswers({ ...criterionAnswers, [criterion.id]: e.target.value })}/>
            </label>
            {answerFormat(criterion) && <small id={'format-' + criterion.id}>{answerFormat(criterion)}</small>}
          </div>)}
          {(!!text || Object.values(answers).some(Boolean)) && <details>
            <summary>Ранее введённый ответ</summary>
            {text && <label>Текст <textarea value={text} onChange={e => setText(e.target.value)}/></label>}
            {Object.entries(answers).map(([key, value]) => <label key={key}>
              Часть {view.parts.findIndex(p => p.id === key) + 1}
              <textarea value={value} onChange={e => setAnswers({ ...answers, [key]: e.target.value })}/>
            </label>)}
          </details>}
        </fieldset> : view.parts.length ? view.parts.map((p, index) => <fieldset className="lc-field" key={p.id}>
          <legend>Часть {index + 1}</legend>
          <VisibleTutor text={p.prompt}
            onVisible={view.questionId ? (from, to) => shown(p.id, from, to) : undefined}/>
          {p.options?.map(option => <label key={option}><input type={p.multiSelect ? 'checkbox' : 'radio'} name={p.id}
            checked={(answers[p.id] || '').split('\n').includes(option)} onChange={e => {
              const chosen = (answers[p.id] || '').split('\n').filter(Boolean)
              const value = p.multiSelect ? (e.target.checked ? [...chosen, option] : chosen.filter(v => v !== option)).join('\n') : option
              setAnswers({ ...answers, [p.id]: value })
            }}/>{option}</label>)}
          {p.allowFreeText && <textarea aria-label={p.prompt} value={answers[p.id] || ''} onChange={e => setAnswers({ ...answers, [p.id]: e.target.value })}/>}
          {criteria.length === 1 && answerFormat(criteria[0]) && <small>{answerFormat(criteria[0])}</small>}
        </fieldset>) : <label className="lc-field">{view.canAnswerText ? 'Текст для преподавателя' : 'Ваш ответ'}
          {criteria.length === 1 && criteria[0].unit && <small>Единица {criteria[0].unit}</small>}
          {criteria.length === 1 && answerFormat(criteria[0]) && <small>{answerFormat(criteria[0])}</small>}
          <textarea value={text} onChange={e => setText(e.target.value)}/>
        </label>}
        {view.options.map(option => <button type="button" key={option} onClick={() => setText(option)}>{option}</button>)}
        {view.canAnswerText && !view.questionId && <button type="button" disabled={busy || draftConflict || !canSend}
          onClick={() => void send(false, false, true)}>Отправить предметный ответ</button>}
        <button className="primary" disabled={busy || draftConflict || !canSend ||
          (!!view.questionId &&
          (!presentationsAvailable || view.presentations?.some(p => p.status !== 'shown')))}
          type="submit">{view.canAnswerText ? 'Отправить сообщение' : 'Отправить'} <ArrowRight/></button>
        {view.questionId && view.actionId && <button type="button" disabled={busy || draftConflict} onClick={() => void send(true)}>Сохранить черновик</button>}
      </form>}
      {writable && !awaitingPresentation && view.actionId && <details ref={helpPanel}>
        <summary>Задать вопрос преподавателю</summary>
        {!canAskHelp && <p role="status">Вопрос недоступен во время самостоятельной работы.
          Для помощи нужно отдельно согласиться на переход к практике, если этот выбор доступен.</p>}
        {canAskHelp && <>
        <p>Вопрос сохранит текущую карточку и не будет считаться ответом.</p>
        {helpAddress && <p>Вопрос связан с выбранной отметкой · версия {helpAddress.revision}.
          <button onClick={() => setHelpAddress(null)}>Убрать связь с отметкой</button></p>}
        <form onSubmit={e => { e.preventDefault(); if (helpText.trim()) void send(false, true) }}>
          <label>Ваш вопрос <textarea value={helpText} onChange={e => setHelpText(e.target.value)}/></label>
          <button disabled={busy || !helpText.trim()}>Спросить преподавателя</button>
        </form>
        </>}
      </details>}
      {view && !awaitingPresentation && meeting.available && ['ready', 'waiting_input'].includes(view.status) && <div>
        {view.actionId && <label>Диктовать
          <select value={voiceHelp ? 'help' : 'response'} onChange={e => setVoiceHelp(e.target.value === 'help')}>
            <option value="response">Ответ или реплику</option>
            <option value="help" disabled={!canAskHelp}>Вопрос преподавателю</option>
          </select>
        </label>}
        {!voiceHelp && voiceFields.length > 0 && <label>Часть для диктовки
          <select value={selectedVoiceField}
            onChange={e => setVoicePart(e.target.value)}>
            {voiceFields.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </label>}
        <CourseVoice scope={[id, view.generation, view.version, view.actionId, view.questionId, voiceHelp, voicePart].join(':')}
          speeches={view.speeches || []} canRecord={!blocked && (voiceHelp ? canAskHelp : !view.parts.length || voiceFields.length > 0)}
          part={voiceHelp ? undefined : selectedVoiceField || (criteria.length === 1 ? 'criterion:' + criteria[0].id : undefined)}
          issue={() => learning('masteryVoiceCall', { id }, {
            generation: view.generation, actionId: view.actionId, questionId: view.questionId,
            purpose: voiceHelp ? 'help' : view.questionId ? 'answer' : view.status === 'waiting_input' && view.actionId ? 'reply' : 'message',
            consent: true,
          }, { csrf, version: view.version, key: crypto.randomUUID() })}
          restore={() => learning('masteryVoiceDraft', { id })}
          onUse={(value, draft) => {
            const part = draft.purpose === 'help' ? '' : selectedVoiceField
            if (draft.purpose === 'help') setHelpText(value)
            else if (part.startsWith('criterion:')) setCriterionAnswers({
              ...criterionAnswers, [part.slice('criterion:'.length)]: value,
            })
            else if (part) setAnswers(old => ({ ...old, [part]: value }))
            else setText(value)
            setVoiceDraft({ id: draft.id, text: draft.text, part, uncertain: draft.uncertain, purpose: draft.purpose })
          }}/>
      </div>}
      <button onClick={() => { polls.current = 0; unknownPolls.current = 0; tell(''); reload(n => n + 1) }}>Проверить статус занятия</button>
    </article>
    {changesSupported && <PersonalChanges id={id} csrf={csrf} account={account}
      stateRevision={[revision, view?.version, view?.status, view?.messages.at(-1)?.id, meeting.meeting?.revision].join(':')}
      onApplied={() => reload(n => n + 1)}/>}
  </>
}
