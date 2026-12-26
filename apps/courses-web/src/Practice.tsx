import { useEffect, useRef, useState } from 'react'
import {
  BookOpen,
  Drama,
  Headphones,
  MessageCircle,
  Mic,
  MicOff,
  Send,
  Settings2,
  Square,
  Volume2,
  X,
} from 'lucide-react'
import { CoursesError, type DTO, type Mutation } from '@persea/courses-contracts'
import { canAnswer, api as core } from './flow'
import { lessonApi, type Lesson, type Mode, type Reply, type Settings } from './lesson-api'
import { PreparedCall } from './prepared-call'
import { LessonCall, type Speech, type Voice } from './lesson-call'

import type { LiveSession } from './live-session'

type Props = {
  live: LiveSession
  capabilities: (caps?: DTO['LiveCapabilities']) => void
  attempt?: DTO['Attempt']
  accepted?: DTO['Progress']['accepted']
  view: DTO['Enrollment']
  session: DTO['Session']
  blocked: boolean
  mutate: (fn: (w: Mutation) => Promise<DTO['Operation']>, label?: string) => Promise<void> | undefined
  sync: (receipt?: DTO['Operation']) => void
  invalid: () => void
}
type Final = Extract<Speech, { type: 'course.v1.final' }>
const memoryLabels = {
  off: 'Память выключена',
  pending: 'Сохраняем в память…',
  ready: 'Память включена',
  unavailable: 'Память недоступна',
}
const labels = {
  answer: 'Проверьте расшифровку',
  clarify: 'Уточните фразу или выберите действие',
  repeat: 'Повторить условие?',
  explain: 'Объяснить задание?',
  sample: 'Показать пример с подсказкой?',
  personal: 'Проверьте сообщение',
  ignore: 'Повторите фразу',
  dispute: 'Оспорить ответ можно в истории',
}
const teachers: Record<string, string> = { tutor: 'Преподаватель', mentor: 'Наставник' }

function useShown(id: string | undefined, shown: () => void) {
  useEffect(() => {
    if (!id) return
    const el = document.getElementById(id)
    if (!el) return
    let frame = 0,
      sent = false
    const check = () => {
      const box = el.getBoundingClientRect()
      if (
        !sent &&
        document.visibilityState === 'visible' &&
        box.height > 0 &&
        box.top >= 0 &&
        box.bottom <= innerHeight
      ) {
        sent = true
        shown()
      }
    }
    const schedule = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(check)
      })
    }
    schedule()
    document.addEventListener('visibilitychange', schedule)
    window.addEventListener('scroll', schedule, true)
    window.addEventListener('resize', schedule)
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('visibilitychange', schedule)
      window.removeEventListener('scroll', schedule, true)
      window.removeEventListener('resize', schedule)
    }
  }, [id])
}

export function Practice({ live, capabilities, attempt, accepted, view, session, blocked, mutate, sync, invalid }: Props) {
  const api = lessonApi(view.enrollmentId)
  const [lesson, setLesson] = useState<Lesson>()
  const latest = useRef<Lesson | undefined>(undefined)
  latest.current = lesson
  const [caps, setCaps] = useState<DTO['LiveCapabilities']>()
  const v2 = !!caps?.protocols.includes("course.v2")
  const [autoSpeak, setAutoSpeak] = useState(false)
  const [feedback, setFeedback] = useState<DTO['FeedbackDelivery']>()
  const [uncertainTurn, setUncertainTurn] = useState('')
  const [legacy, setLegacy] = useState(false)
  const [switching, setSwitching] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [partial, setPartial] = useState('')
  const [turn, setTurn] = useState<Final>()
  const [reply, setReply] = useState<Reply>()
  const [shownReply, setShownReply] = useState<string>()
  const [sent, setSent] = useState('')
  const [listening, setListening] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [historical, setHistorical] = useState<DTO['FeedbackDelivery']>()
  const [preparing, setPreparing] = useState(false)
  const [voice, setVoice] = useState<Voice>('auto')
  const admittedMode = useRef<number | undefined>(undefined)
  const line = useRef<LessonCall | undefined>(undefined)
  const pendingCall = useRef<PreparedCall<LessonCall> | undefined>(undefined)
  const preparedIntent = useRef<AbortSignal | undefined>(undefined)
  const callRun = useRef(0)
  const pendingMessage = useRef<
    { text: string; modality: 'text' | 'speech'; scopeRev: string; write: Mutation } | undefined
  >(undefined)
  const activeTurn = useRef('')
  const mounted = useRef(true)
  const runId = useRef(0)
  const updateId = useRef(0)
  live.scope = lesson
  live.stop = () => line.current?.stop()
  live.replay = (selected) => {
    if (busy || preparing || blocked || listening || !lesson || view.paused || !v2 || !caps?.feedback) return
    void repeatFeedback(selected)
  }
  const current = view.current
  const chat = !!lesson?.conversation
  const completedCard = !current && !!view.feedback && !view.pendingOperation && !view.paused
  const locked = !!uncertainTurn || blocked || busy || (!lesson && !legacy) ||
    (!canAnswer(view) && !(chat && completedCard))
  const write = (version = view.version): Mutation => ({
    version,
    csrf: session.csrf,
    key: crypto.randomUUID(),
  })
  const reset = () => {
    pendingMessage.current = undefined
    activeTurn.current = ''
    setPartial('')
    setTurn(undefined)
    setDraft('')
  }
  function disconnect() {
    pendingCall.current?.cancel()
    if (pendingCall.current) live.cancel()
    pendingCall.current = undefined
    setPreparing(false)
    line.current?.close()
    line.current = undefined
    setPlaying(false)
    setListening(false)
  }
  function clearScope() {
    live.cancel()
    setFeedback(undefined)
    setHistorical(undefined)
    setUncertainTurn('')
    runId.current++
    disconnect()
    reset()
    setReply(undefined)
    setSent('')
  }
  function failure(e: unknown) {
    if (e instanceof CoursesError) {
      if ([401, 403].includes(e.status)) {
        clearScope()
        setLesson(undefined)
        invalid()
        return
      }
      if ([409, 412].includes(e.status)) {
        live.cancel()
        disconnect()
        setNotice('Занятие изменилось. Проверьте задание и выбранный режим.')
        sync()
        return
      }
    }
    setNotice('Нет подтверждения операции. Проверьте связь и обновите занятие.')
  }
  const applyLesson = (next: Lesson) => {
    if (
      latest.current &&
      (latest.current.scopeRev !== next.scopeRev ||
        latest.current.generation !== next.generation ||
        latest.current.lessonId !== next.lessonId)
    )
      clearScope()
    setLegacy(false)
    setLesson((old) =>
      old?.lessonId === next.lessonId && old.modeRev > next.modeRev
        ? { ...next, mode: old.mode, modeRev: old.modeRev }
        : next,
    )
  }
  useEffect(() => {
    mounted.current = true
    const close = () => {
      clearScope()
    }
    const hide = () => {
      if (document.hidden && pendingCall.current?.intention === live.signal) stopSpeech()
    }
    document.addEventListener('visibilitychange', hide)
    window.addEventListener('pagehide', close)
    return () => {
      mounted.current = false
      live.toggle(false)
      live.replay = live.scope = live.stop = undefined
      runId.current++
      line.current?.close()
      document.removeEventListener('visibilitychange', hide)
      window.removeEventListener('pagehide', close)
    }
  }, [])
  useEffect(() => {
    const read = () => {
      const n = ++updateId.current
      const publish = (next?: DTO['LiveCapabilities']) => {
        if (!mounted.current || n !== updateId.current) return
        capabilities(next)
        setCaps(next)
        if (!next?.autoSpeak || !next.protocols.includes('course.v2')) {
          if (live.enabled) disconnect()
          live.toggle(false)
          setAutoSpeak(false)
          setFeedback(undefined)
        }
      }
      void api.capabilities().then(publish).catch((e) => {
        publish()
        if (n === updateId.current && e instanceof CoursesError && [401, 403].includes(e.status)) failure(e)
      })
      void api
        .read()
        .then((next) => {
          if (mounted.current && n === updateId.current) applyLesson(next)
        })
        .catch((e) => {
          if (!mounted.current || n !== updateId.current) return
          if (e instanceof CoursesError && e.status === 404) {
            if (latest.current) clearScope()
            setLesson(undefined)
            setLegacy(true)
            return
          }
          failure(e)
        })
    }
    read()
    window.addEventListener('focus', read)
    return () => {
      updateId.current++
      window.removeEventListener('focus', read)
    }
  }, [view])
  useEffect(() => {
    if (view.paused) {
      clearScope()
      live.toggle(false)
      setAutoSpeak(false)
    } else {
      runId.current++
      disconnect()
      reset()
      setReply(undefined)
      setSent('')
      if (current && !view.pendingOperation) setFeedback(undefined)
      if (!current || view.pendingOperation) setUncertainTurn('')
    }
    setNotice('')
  }, [current?.attemptId, view.paused, view.pendingOperation])
  useEffect(() => {
    const pending = pendingCall.current
    if (pending && !pending.matches(lesson)) {
      pending.cancel()
      pendingCall.current = undefined
      if (live.signal === pending.intention) live.cancel()
      setPreparing(false)
    }
  }, [lesson?.lessonId, lesson?.scopeRev, lesson?.generation, lesson?.modeRev])
  useEffect(() => {
    disconnect()
    activeTurn.current = ''
    setPartial('')
    if (turn) reset()
  }, [current?.deliveryId])

  async function changeMode(mode: Mode) {
    if (!lesson || switching || mode === lesson.mode) return
    setSwitching(true)
    try {
      const receipt = await api.setMode(mode, write(lesson.modeRev))
      setLesson((old) =>
        old && old.lessonId === lesson.lessonId && receipt.modeRev >= old.modeRev
          ? { ...old, ...receipt }
          : old,
      )
      if (listening || draft || turn)
        setNotice('Новый режим действует со следующей фразы. Этот ввод останется на проверке.')
    } catch (e) {
      failure(e)
    } finally {
      setSwitching(false)
    }
  }
  // Cancel locally when a peer starts revocation, even before the settings
  // write returns. A peer can only stop speech, never grant access.
  const peer = useRef<BroadcastChannel | undefined>(undefined)
  useEffect(() => {
    if (!v2 || !lesson?.scopeRev || typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel('course-stop-' + lesson.scopeRev)
    peer.current = channel
    channel.onmessage = ({ data }) => {
      if (data?.type !== 'revoke' || typeof data.nonce !== 'string') return
      const drained = line.current?.revokeOutput()
      live.cancel()
      setPreparing(false)
      setHistorical(undefined)
      if (drained) void drained.then(() => {
        if (peer.current === channel) channel.postMessage({ type: 'stopped', nonce: data.nonce })
      })
      runId.current++
      setReply(undefined)
      setSent('')
    }
    return () => {
      peer.current = undefined
      channel.close()
    }
  }, [v2, lesson?.scopeRev])

  async function settings(patch: Settings, speakAfterSwitch = false) {
    if (!lesson || busy || blocked || draft || turn) return
    clearScope()
    setBusy(true)
    setNotice('')
    const id = ++updateId.current
    try {
      const channel = peer.current
      if (patch.memory === false && channel) {
        // A missing, frozen or disconnected peer must not block revocation.
        await new Promise<void>((resolve) => {
          const nonce = crypto.randomUUID()
          const done = () => {
            window.clearTimeout(timer)
            channel.removeEventListener('message', ack)
            resolve()
          }
          const ack = ({ data }: MessageEvent) => {
            if (data?.type === 'stopped' && data.nonce === nonce) done()
          }
          const timer = window.setTimeout(done, 120)
          channel.addEventListener('message', ack)
          try { channel.postMessage({ type: 'revoke', nonce }) } catch { done() }
        })
      }
      const scopeRun = runId.current
      const next = await api.settings(patch, lesson.scopeRev, write())
      if (!mounted.current || id !== updateId.current || scopeRun !== runId.current) return
      applyLesson(next)
      // Only the explicit interruption button may start this new microphone.
      if (speakAfterSwitch && next.conversation && next.scope === 'role' && !document.hidden) {
        await withCall((call) => call.listen(), next)
      }
    } catch (e) {
      failure(e)
    } finally {
      setBusy(false)
    }
  }

  const received = useRef<(e: Speech) => void>(() => {})
  received.current = (e) => {
    if (e.type === 'course.v1.start') {
      if (lesson) live.begin('voice', lesson)
      activeTurn.current = e.turnId
      setPartial('Слушаю…')
      return
    }
    if (e.turnId !== activeTurn.current) return
    if (e.type === 'course.v1.partial') {
      setPartial(e.text)
      return
    }
    activeTurn.current = ''
    setPartial('')
    line.current?.mute()
    const { decision } = e
    if (decision.status === 'duplicate' && !decision.operationId) {
      void reconcile(e.turnId)
      return
    }
    if (decision.status === 'accepted' || decision.status === 'duplicate') {
      if (!decision.operationId) return void reconcile(e.turnId)
      live.bind(decision.operationId, live.signal)
      setNotice('Ответ принят. Проверяем результат…')
      sync({ state: 'accepted', operationId: decision.operationId, attemptId: current?.attemptId })
      return
    }
    if (decision.status === 'stale') {
      disconnect()
      setNotice('Занятие изменилось. Проверьте текущую карточку.')
      sync()
      return
    }
    const intent = decision.intent ?? 'clarify'
    setNotice(labels[intent])
    if (intent === 'ignore' || intent === 'dispute' || !e.text.trim() || draft || turn) return
    setTurn(e)
    setDraft(decision.text ?? e.text)
  }

  async function reconcile(turnId: string) {
    const id = runId.current
    setUncertainTurn(turnId)
    setNotice('Связь прервалась. Сверяем ответ…')
    setBusy(true)
    try {
      const receipt = await api.turn(turnId)
      if (id !== runId.current) return
      if (receipt.status !== 'recording') setUncertainTurn('')
      if (receipt.status === 'accepted' && receipt.operationId) {
        live.cancel()
        sync({ state: 'accepted', operationId: receipt.operationId, attemptId: current?.attemptId })
      }
      setNotice(
        receipt.status === 'accepted'
          ? 'Ответ принят. Проверяем результат…'
          : 'Голосовой ответ не подтверждён. Проверьте состояние задания.',
      )
    } catch {
      if (id === runId.current)
        setNotice('Подтверждение пока не получено. Обновите занятие перед новой попыткой.')
    } finally {
      setBusy(false)
      if (id === runId.current) sync()
    }
  }
  function createCall(lost?: () => void) {
    const call: LessonCall = new LessonCall({
      input: (e) => {
        if (line.current === call) received.current(e)
      },
      playing: (value) => { if (line.current === call) setPlaying(value) },
      listening: (value) => { if (line.current === call) setListening(value) },
      speechFailed: () => {
        if(line.current===call)setNotice('Озвучивание недоступно. Текст остаётся на экране. Можно повторить озвучивание.')
      },
      failed: (code) => {
        if (line.current !== call) return lost?.()
        line.current = undefined
        const turnId = activeTurn.current
        activeTurn.current = ''
        setPartial('')
        setNotice(
          code === 'autoplay' ? 'Браузер заблокировал звук. Нажмите кнопку воспроизведения.'
          : code === 'tts'
            ? 'Озвучивание недоступно. Текст остаётся на экране.'
            : 'Голосовая связь прервана. Проверьте состояние задания или ответьте текстом.',
        )
        if (code === 'authority') {
          clearScope()
          invalid()
        } else if (turnId) void reconcile(turnId)
        else sync()
      },
    })
    return call
  }

  async function withCall(action: (line: LessonCall) => Promise<void> | void, target = lesson) {
    if (!target || busy || blocked) return
    const run = ++callRun.current
    setBusy(true)
    setNotice('')
    let call = line.current
    try {
      if (call && admittedMode.current !== target.modeRev && !listening) {
        disconnect()
        call = undefined
      }
      if (!call) {
        call = createCall()
        line.current = call
        admittedMode.current = target.modeRev
        const ticket = v2 ? await api.openLive(target, write()) : await api.open(target, write())
        if (line.current !== call) return
        if (new URL(ticket.url).pathname !== (v2 ? '/course.v2' : '/course.v1'))
          throw new Error('Voice ticket version mismatch')
        await call.connect(ticket)
      }
      // A late connection must never operate on a replacement call.
      if (line.current === call) await action(call)
    } catch (e) {
      if (line.current !== call) return
      disconnect()
      if (e instanceof CoursesError) failure(e)
      else setNotice('Проверьте микрофон и доступ к звуку. Можно продолжить текстом.')
    } finally {
      if (run === callRun.current && mounted.current) setBusy(false)
    }
  }

  const replyId = reply ? 'reply-' + reply.messageId : undefined
  useShown(replyId, () => {
    if (!reply) return
    const id = runId.current
    const intent = live.signal
    void api.shown(reply, write()).then(() => {
      if (runId.current === id) setShownReply(reply.messageId)
    }).catch((e) => {
      if (runId.current === id) {
        if (live.signal === intent) stopSpeech()
        setReply(undefined)
        setSent('')
        failure(e)
      }
    })
  })

  async function message() {
    if (!lesson || locked || !draft.trim()) return
    setBusy(true)
    setNotice('')
    const id = runId.current
    if (!turn) live.begin('message', lesson)
    const signal = live.signal
    line.current?.mute()
    line.current?.stop()
    try {
      const text = draft.trim()
      const modality = turn && draft === turn.text ? 'speech' : 'text'
      const pending = pendingMessage.current
      if (
        !pending ||
        pending.scopeRev !== lesson.scopeRev ||
        pending.modality !== modality ||
        pending.text !== text
      ) {
        pendingMessage.current = { text, modality, scopeRev: lesson.scopeRev, write: write() }
      }
      const responseJob = api.message(text, modality, lesson.scopeRev, pendingMessage.current!.write)
      if (import.meta.env.VITE_COURSES_LIVE_PREPARE === '1' && autoSpeak && canSpeak &&
          !document.hidden && !listening && !line.current && !signal.aborted &&
          pendingCall.current?.intention !== signal) {
        pendingCall.current?.cancel()
        const mutation = write()
        const pending = new PreparedCall(signal, lesson,
          (cancel) => api.prepareLiveCall(lesson, mutation, cancel), createCall)
        pendingCall.current = pending
        preparedIntent.current = signal
        signal.addEventListener('abort', () => {
          if (pendingCall.current === pending) {
            pendingCall.current = undefined
            if (mounted.current) setPreparing(false)
          }
        }, { once: true })
      }
      const response = await responseJob
      if (id !== runId.current) return
      setSent(draft.trim())
      live.bind(response.messageId, signal)
      setReply(response)
      setLesson((old) => old && { ...old, memoryState: response.memoryState })
      reset()
    } catch (e) {
      // Only cancel this message's speculative connection. A newer intent
      // may already own a different call.
      if (id === runId.current && live.signal === signal) {
        const pending = pendingCall.current
        if (pending?.intention === signal) {
          pending.cancel()
          pendingCall.current = undefined
        }
        live.cancel()
        setPreparing(false)
        failure(e)
      }
    } finally {
      setBusy(false)
    }
  }
  async function discard() {
    live.cancel()
    if (turn) {
      setBusy(true)
      try {
        await api.resolve(turn.turnId, { inputRev: turn.inputRev, decision: 'discard' }, write())
      } catch (e) {
        failure(e)
      } finally {
        setBusy(false)
      }
    }
    reset()
    setNotice('')
  }
  function submit(decision: 'confirmAnswer' | 'repeat' | 'explain' | 'sample' = 'confirmAnswer') {
    if (locked || !draft.trim()) return
    if (chat) return void message()
    if (!current) return
    if (!turn && lesson) live.begin('answer', lesson)
    if (decision !== 'confirmAnswer') live.asHelp()
    line.current?.mute()
    line.current?.stop()
    void mutate(async (w) => {
      if (!turn) {
        return core.submit(view.enrollmentId, current.attemptId, { action: 'answer', text: draft.trim() }, w)
      }
      const op = await api.resolve(
        turn.turnId,
        { inputRev: turn.inputRev, decision, text: draft.trim(), edited: draft.trim() !== turn.text },
        w,
      )
      if (!('operationId' in op)) throw new CoursesError('stale_version', 412)
      reset()
      setNotice('')
      return op
    }, 'Отправляем…')
  }


  const canSpeak = !!lesson?.capabilities.voice && v2 && !!caps?.autoSpeak
  const feedbackAvailable = v2 && caps?.feedback && !!lesson && !view.paused &&
    !view.pendingOperation && !!attempt?.operationId && !blocked

  async function fetchFeedback(target = attempt) {
    if (!target?.operationId || !lesson) throw new CoursesError('stale_version', 412)
    const result = await api.feedback({
      attemptId: target.attemptId, operationId: target.operationId, scopeRev: lesson.scopeRev,
      generation: lesson.generation, locale: 'ru',
    }, write())
    if (result.resultRev !== target.revision) throw new CoursesError('stale_version', 412)
    return result
  }

  useEffect(() => {
    setFeedback(undefined)
    if (!feedbackAvailable) return
    let stopped = false
    void fetchFeedback().then((result) => {
      if (!stopped) setFeedback(result)
    }).catch((e) => {
      if (stopped) return
      if (e instanceof CoursesError && [401, 403].includes(e.status)) failure(e)
      else setNotice('Разбор недоступен. Результат сохранён.')
    })
    return () => { stopped = true }
  }, [feedbackAvailable, attempt?.operationId, attempt?.revision, lesson?.scopeRev, view.version])

  function stopSpeech() {
    live.cancel()
    line.current?.stop()
    setPreparing(false)
    setHistorical(undefined)
  }

  function play(id: string, revision: string, automatic = false) {
    setHistorical(undefined)
    const signal = live.signal
    if (automatic && (document.hidden || signal.aborted)) return
    setPreparing(true)
    const pending = pendingCall.current
    // A failed or discarded preparation must never open a replacement call.
    if (automatic && preparedIntent.current === signal && pending?.intention !== signal) {
      setPreparing(false)
      setNotice('Автоозвучивание недоступно. Ответ можно прочитать или воспроизвести вручную.')
      return
    }
    if (pending && pending.intention === signal) {
      const run = runId.current
      const valid = () => mounted.current && !signal.aborted && runId.current === run &&
        !document.hidden && pendingCall.current === pending && !line.current
      void pending.take(() => valid() ? latest.current : undefined).then((call) => {
        if (!valid()) return call?.close()
        if (!call) {
          setNotice('Автоозвучивание недоступно. Ответ можно прочитать или воспроизвести вручную.')
          return
        }
        line.current = call
        admittedMode.current = lesson?.modeRev
        call.speak(id, voice, revision)
      }).finally(() => {
        if (pendingCall.current === pending) {
          pendingCall.current = undefined
          if (mounted.current) setPreparing(false)
        }
      })
      return
    }
    void withCall((call) => {
      if (!signal.aborted && (!automatic || !document.hidden)) call.speak(id, voice, revision)
    }).finally(() => { if (mounted.current) setPreparing(false) })
  }

  // Claim synchronously before connecting. A second effect, tab or reconnect
  // has no local intent for this result. Explicit playback is a new request.
  useEffect(() => {
    if (!lesson || !autoSpeak || !canSpeak || blocked || busy || listening ||
        view.paused || view.pendingOperation || partial || draft || turn) return
    if (chat && reply && shownReply === reply.messageId && live.claim(reply.messageId, reply.contentRev, lesson))
      play(reply.messageId, reply.digest, true)
    else if (!current && feedback && attempt?.operationId &&
             feedback.resultRev === attempt.revision && live.claim(attempt.operationId, feedback.resultRev, lesson))
      play(feedback.deliveryId, feedback.contentRev, true)
    else if (current?.shown && live.helpSource && live.claim(live.helpSource, current.deliveryId, lesson))
      play(current.deliveryId, current.digest, true)
  }, [lesson, autoSpeak, canSpeak, blocked, busy, listening, feedback, attempt, reply, shownReply, current,
      view.paused, view.pendingOperation, chat, draft, turn, partial])

  function toggleAudio() {
    live.toggle(!live.enabled)
    setAutoSpeak(live.enabled)
    if (!live.enabled) stopSpeech()
  }

  async function repeatFeedback(selected?: DTO['Attempt']) {
    stopSpeech()
    const signal = live.signal
    setPreparing(true)
    try {
      const result = await fetchFeedback(selected)
      if (signal.aborted) return
      if (selected && selected.operationId !== attempt?.operationId) setHistorical(result)
      else setFeedback(result)
      await withCall((call) => {
        if (!signal.aborted) call.speak(result.deliveryId, voice, result.contentRev)
      })
    } catch (e) {
      if (signal.aborted) return
      setFeedback(undefined)
      failure(e)
    } finally {
      if (mounted.current) setPreparing(false)
    }
  }

  const audible = playing || preparing
  if (view.paused) return null
  const disableSettings = blocked || busy || !!draft || !!turn || listening
  const delivery = reply?.messageId ?? current?.deliveryId
  const scenes = lesson?.scenes ?? []
  const selectedScene = scenes.findIndex((s) => s.sceneId === lesson?.sceneId)
  const sceneLabel = (index: number) => scenes[index].role + ' · ' + (index + 1)
  return (
    <>
      {lesson && (
        <div className="practice">
          <div className="practice-top">
            <div className="toggle" role="group" aria-label="Сдача голосового ответа">
              <button
                disabled={switching}
                aria-pressed={lesson.mode === 'review'}
                onClick={() => void changeMode('review')}
              >
                С проверкой
              </button>
              <button
                disabled={switching}
                aria-pressed={lesson.mode === 'auto'}
                onClick={() => void changeMode('auto')}
              >
                Автоматически
              </button>
            </div>
            {canSpeak && <button data-testid="auto-speak" aria-pressed={autoSpeak}
              onClick={toggleAudio} className="auto-speak">
              <Volume2 />Ответы вслух
            </button>}
            <details className="preferences">
              <summary>
                <Settings2 />
                Настройки
              </summary>
              <div>
                <label>
                  Преподаватель
                  <select
                    disabled={disableSettings}
                    value={lesson.agentId}
                    onChange={(e) => void settings({ agentId: e.target.value })}
                  >
                    {lesson.agents.map((a) => (
                      <option key={a} value={a}>
                        {teachers[a] || a}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Голос
                  <select
                    disabled={audible}
                    value={voice}
                    onChange={(e) => setVoice(e.target.value as Voice)}
                  >
                    <option value="auto">По языку текста</option>
                    <option value="en">Английский</option>
                    <option value="ru">Русский</option>
                  </select>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={lesson.memoryEnabled}
                    disabled={disableSettings || !lesson.capabilities.memory}
                    onChange={(e) => void settings({ memory: e.target.checked })}
                  />{' '}
                  Использовать память
                </label>
                {current && scenes.length > 0 && (
                  <label className="scene-picker">
                    Сохранённая сцена
                    <select
                      value={
                        chat && lesson.scope === 'role' && selectedScene >= 0 ? (lesson.sceneId ?? '') : ''
                      }
                      disabled={disableSettings}
                      onChange={(e) =>
                        void settings({ scope: 'role', conversation: true, sceneId: e.target.value })
                      }
                    >
                      <option disabled value="">
                        Выберите сцену для разговора
                      </option>
                      {scenes.map((scene, index) => (
                        <option key={scene.sceneId} value={scene.sceneId}>
                          {sceneLabel(index)}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {current && (
                  <div className="tools">
                    <button
                      disabled={disableSettings}
                      onClick={() => void settings({ scope: 'role', conversation: true, scene: 'new' })}
                    >
                      Новая сцена
                    </button>
                  </div>
                )}
              </div>
            </details>
          </div>
          <p className="voice-note">
            {chat
              ? current ? 'Разговор без оценки. Задание остаётся открытым.' : 'Разговор без оценки. Результат сохранён.'
              : lesson.mode === 'review'
                ? 'Проверьте расшифровку и нажмите «Отправить».'
                : 'Ясный устный ответ отправится сам. Текст отправляете вы.'}
          </p>
          <div className="practice-meta">
            <span>{memoryLabels[lesson.memoryState]}</span>
            {lesson.capabilities.voice && navigator.mediaDevices ? (
              <span>{listening ? 'Микрофон включён' : 'Микрофон выключен'}</span>
            ) : (
              <span>Микрофон недоступен</span>
            )}
          </div>
          {(current || completedCard) && (
            <div className="purposes" role="group" aria-label="Назначение реплики">
              <button
                disabled={disableSettings}
                aria-pressed={!chat}
                onClick={() => void settings({ scope: 'role', scene: 'resume', conversation: false })}
              >
                <BookOpen />
                Задание
              </button>
              <button
                disabled={disableSettings}
                aria-pressed={chat && lesson.scope === 'role'}
                onClick={() => void settings({ scope: 'role', conversation: true })}
              >
                <Drama />В роли
              </button>
              <button
                disabled={disableSettings}
                aria-pressed={lesson.scope === 'personal'}
                onClick={() => void settings({ scope: 'personal', conversation: true })}
              >
                <MessageCircle />
                Лично
              </button>
            </div>
          )}
          {chat && lesson.scope === 'role' && selectedScene >= 0 && (
            <p className="voice-note">Сейчас в разговоре · {sceneLabel(selectedScene)}</p>
          )}
          {!chat && accepted && (
            (accepted.operationId === view.pendingOperation && accepted.attemptId === current?.attemptId) ||
            (accepted.attemptId === attempt?.attemptId && accepted.operationId === attempt.operationId)
          ) && (
            <div className="accepted" data-testid="accepted-answer">
              Принятый ответ · {{typed: 'текст', edited: 'исправленная расшифровка', speech: 'голос'}[accepted.origin]}
              <strong>{accepted.text}</strong>
            </div>
          )}
        </div>
      )}
      {uncertainTurn && <button disabled={busy || blocked}
        onClick={() => void reconcile(uncertainTurn)}>Сверить ответ</button>}
      {historical && audible && <div className="feedback" aria-live="polite">
        <strong>Разбор из истории</strong>
        {historical.parts.map((p) => <span key={p.start} lang={p.lang}> {p.text}</span>)}
        <button onClick={stopSpeech}>Остановить разбор из истории</button>
      </div>}
      {feedback && <div data-testid="teacher-feedback" aria-live="polite" className="feedback">
        {feedback.parts.map((part, i) => <span key={part.start} lang={part.lang}>{i ? ' ' : ''}{part.text}</span>)}
      </div>}
      {!current && !chat && lesson?.capabilities.voice && (audible || feedbackAvailable) && (
        <div className="voice-actions">
          {completedCard && v2 && (
            <button data-testid="interrupt-feedback"
              disabled={disableSettings || !navigator.mediaDevices?.getUserMedia}
              onClick={() => {
                stopSpeech()
                void settings({ scope: 'role', scene: 'resume', conversation: true }, true)
              }}>
              <Mic />{audible ? 'Перебить и спросить в роли' : 'Спросить голосом в роли'}
            </button>
          )}
          <button data-testid="replay-feedback" disabled={!audible && busy}
            onClick={() => audible ? stopSpeech() : void repeatFeedback()}>
            {audible ? <><Square />Остановить</> : <><Volume2 />Повторить разбор</>}
          </button>
        </div>
      )}
      {notice && (
        <p className="voice-note" role="status">
          {notice}
        </p>
      )}
      {(current || (chat && completedCard)) && (
        <>
          {chat && reply && (
            <div className="dialogue">
              <p>{sent}</p>
              <p id={replyId}>{reply.text}</p>
            </div>
          )}
          {lesson?.capabilities.voice && (
            <div className="voice-actions">
              <button
                className="mic"
                aria-pressed={listening}
                disabled={
                  !listening && (locked || !!draft || !!turn || !navigator.mediaDevices?.getUserMedia)
                }
                onClick={() => {
                  if (listening) return line.current?.mute()
                  stopSpeech()
                  void withCall((call) => call.listen())
                }}
              >
                {listening ? (
                  <>
                    <MicOff />
                    Выключить микрофон
                  </>
                ) : (
                  <>
                    <Mic />
                    Говорить
                  </>
                )}
              </button>
              {delivery && (!chat || reply) && (
                <button
                  disabled={!audible && (busy || blocked)}
                  onClick={() => {
                    if (audible) return stopSpeech()
                    live.cancel()
                    const revision = reply?.digest ?? current?.digest
                    if (revision) play(delivery, revision)
                  }}
                >
                  {audible ? (
                    <>
                      <Square />
                      Остановить
                    </>
                  ) : (
                    <>
                      <Volume2 />
                      Озвучить
                    </>
                  )}
                </button>
              )}
            </div>
          )}
          {partial && (
            <p className="partial" aria-live="polite">
              <Headphones />
              {partial}
            </p>
          )}
          {turn && !chat && (
            <div className="tools">
              <button disabled={locked} onClick={() => submit('repeat')}>
                Повтор условия
              </button>
              <button disabled={locked} onClick={() => submit('explain')}>
                Это вопрос
              </button>
              <button disabled={locked} onClick={() => submit('sample')}>
                Дать образец
              </button>
            </div>
          )}
          <form
            className="answer"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <label>
              {chat ? (lesson?.scope === 'personal' ? 'Личное сообщение' : 'Реплика в роли') : 'Ваш ответ'}
              <textarea
                value={draft}
                disabled={locked || listening || !!partial}
                onChange={(e) => {
                  if (!turn && !draft && audible) stopSpeech()
                  setDraft(e.target.value)
                }}
                placeholder={chat ? 'Напишите сообщение…' : 'Напишите ответ…'}
                rows={2}
              />
            </label>
            <div>
              {draft || turn ? (
                <button disabled={busy || blocked} type="button" onClick={() => void discard()}>
                  <X />
                  Отменить
                </button>
              ) : (
                current && !chat &&
                view.allowedActions.includes('skip') && (
                  <button
                    type="button"
                    disabled={locked || listening}
                    onClick={() => {
                      if (lesson) live.begin('answer', lesson)
                      line.current?.stop()
                      void mutate((w) =>
                        core.submit(view.enrollmentId, current.attemptId, { action: 'skip' }, w),
                      )
                    }}
                  >
                    Пропустить
                  </button>
                )
              )}
              <button className="primary" disabled={locked || !draft.trim() || listening}>
                Отправить <Send />
              </button>
            </div>
          </form>
        </>
      )}
    </>
  )
}
