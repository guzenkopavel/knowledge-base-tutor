import Learning from "./Learning"
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Circle,
  CircleCheck,
  Coffee,
  Lightbulb,
  LogOut,
  MessageCircleQuestion,
  Pause,
  RotateCcw,
  Sparkles,
} from 'lucide-react'
import { CoursesError, checkCapabilities, type DTO, type Mutation } from '@persea/courses-contracts'
import { api, message, readLessonState, send, verifySession, wait } from './flow'
import { Practice } from './Practice'
import { lessonApi, waitOperation } from './lesson-api'
import { delayed, LiveSession } from './live-session'
import { Art } from './Art'
import './style.css'

type Session = DTO['Session']
type View = DTO['Enrollment']
type Op = DTO['Operation']
const storageKey = 'persea-course'
const clear = () => sessionStorage.removeItem(storageKey)
function remember(session: Session, id?: string, key?: string) {
  sessionStorage.setItem(storageKey, JSON.stringify({ sessionId: session.sessionId, id, key }))
}

function App() {
  const [session, setSession] = useState<Session>()
  const [catalog, setCatalog] = useState<DTO['Course'][]>([])
  const [view, setView] = useState<View>()
  const [progress, setProgress] = useState<DTO['Progress']>()
  const [busy, setBusy] = useState('Загружаем курсы…')
  const [error, setError] = useState('')
  const [material, setMaterial] = useState('')
  const [question, setQuestion] = useState(false)
  const [refresh, setRefresh] = useState(false)
  const [live] = useState(() => new LiveSession())
  const [slow, setSlow] = useState(false)
  const [hasFeedback, setHasFeedback] = useState(false)
  const canWait = useRef(false)
  const observer = useRef<AbortController | undefined>(undefined)
  const guard = useRef(false)
  const mounted = useRef(true)
  const previous = useRef<View | undefined>(undefined)
  const current = view?.current
  const has = (action: View['allowedActions'][number]) => view?.allowedActions.includes(action)
  const blocked = !!busy || refresh

  function update(next?: View, goals?: DTO['Progress']) {
    if (
      !next ||
      next.current?.attemptId !== previous.current?.current?.attemptId ||
      next.enrollmentId !== previous.current?.enrollmentId ||
      next.pendingOperation
    ) {
      setQuestion(false)
      setMaterial('')
    }
    if (!next || next.paused || next.enrollmentId !== previous.current?.enrollmentId) {
      live.toggle(false)
      canWait.current = false
      setHasFeedback(false)
    }
    previous.current = next
    setView(next)
    setProgress(goals)
  }

  function reset() {
    clear()
    setSession(undefined)
    setCatalog([])
    update()
    setRefresh(false)
  }

  async function verify(s: Session) {
    verifySession(s.sessionId, (await api.session()).sessionId)
    if (!mounted.current) throw new CoursesError('session_expired', 401)
  }

  async function list(s: Session) {
    const data = await api.catalog()
    await verify(s)
    remember(s)
    setCatalog(data.courses)
    update()
  }

  async function load(s: Session, id: string, receipt?: Op) {
    remember(s, id)
    const controller = new AbortController()
    observer.current = controller
    const { signal } = controller
    let timer: number | undefined
    function cancelTimer() {
      clearTimeout(timer)
      timer = undefined
      setSlow(false)
    }
    function checking() {
      if (timer !== undefined) return
      const start = performance.now()
      setBusy('Ответ принят. Проверяем результат…')
      const tick = () => {
        if (signal.aborted) return
        const now = performance.now()
        if (delayed(start, now)) setSlow(true)
        else timer = window.setTimeout(tick, Math.ceil(4000 - (now - start)))
      }
      tick()
    }
    function uncertain() {
      cancelTimer()
      setBusy('Сверяем ответ…')
    }
    window.addEventListener('offline', uncertain)
    let op = receipt
    try {
      if (receipt?.attemptId && ['accepted', 'processing'].includes(receipt.state)) checking()
      while (!signal.aborted) {
        const { next, progress } = await readLessonState(api, id, signal)
        await verify(s)
        if (signal.aborted) return
        update(next, progress)
        const pending = next.pendingOperation
        if (!pending) break
        if (next.current) checking()
        else if (timer === undefined) setBusy('Готовим занятие…')
        let cursor: string | undefined
        while (canWait.current && !signal.aborted) {
          try {
            const data = await waitOperation(pending, cursor, signal)
            if (!data) continue
            cursor = data.cursor
            op = data.operation
            if (!['accepted', 'processing'].includes(op.state)) break
          } catch (e) {
            if (signal.aborted) return
            if (!(e instanceof CoursesError && [404, 405, 501].includes(e.status))) throw e
            canWait.current = false
          }
        }
        if (signal.aborted) return
        if (!canWait.current) op = await api.operation(pending)
        if (op?.state === 'requires_review' || op?.state === 'reconciling') {
          setError(op.state === 'requires_review'
            ? 'Нужен пересмотр. Ответ сохранён.'
            : 'Сверяем ответ. Обновите состояние позже.')
          setRefresh(true)
          return
        }
        if (op?.state === 'confirmed' || op?.state === 'rejected') cancelTimer()
        else await wait()
      }
      if (!signal.aborted && op?.state === 'rejected')
        setError('Операция отклонена. ' + message(new CoursesError(op.code || 'unavailable')))
    } catch (e) {
      if (!signal.aborted) throw e
    } finally {
      window.removeEventListener('offline', uncertain)
      cancelTimer()
      observer.current = undefined
    }
  }

  async function recover(s: Session) {
    const saved = JSON.parse(sessionStorage.getItem(storageKey) || '{}')
    if (saved.sessionId !== s.sessionId) {
      update()
      setCatalog([])
      return list(s)
    }
    let id = saved.id
    if (saved.key) {
      setBusy('Сверяем ответ…')
      try {
        id = (await api.lookup(saved.key)).enrollmentId || id
      } catch (e) {
        if (!(e instanceof CoursesError && e.status === 404)) throw e
        setError('Подтверждение не найдено. Проверьте задание перед повторной отправкой.')
      }
    }
    if (id) {
      setCatalog((await api.catalog()).courses)
      return load(s, id)
    }
    return list(s)
  }

  async function run(label: string, fn: () => Promise<void>) {
    if (guard.current) return
    guard.current = true
    setError('')
    setBusy(label)
    setRefresh(false)
    try {
      await fn()
    } catch (e) {
      if (e instanceof CoursesError && e.status === 401) reset()
      else if (e instanceof CoursesError && e.status === 403) {
        update()
        setCatalog([])
        clear()
        setRefresh(true)
      } else if (session && e instanceof CoursesError && [409, 412].includes(e.status)) {
        try {
          await recover(session)
        } catch {
          setRefresh(true)
        }
      } else if (!(e instanceof CoursesError && e.status === 422)) setRefresh(true)
      live.cancel()
      setError((!(e instanceof CoursesError) || e.status >= 500 ? 'Сверяем ответ. ' : '') + message(e))
    } finally {
      guard.current = false
      setBusy('')
    }
  }

  function boot(token?: string) {
    return run('Открываем курсы…', async () => {
      let s: Session
      try {
        s = token ? await api.login(token) : await api.session()
      } catch (e) {
        if (!token && e instanceof CoursesError && e.status === 401) {
          reset()
          return
        }
        throw e
      }
      setSession(s)
      if (token) localStorage.setItem(storageKey, crypto.randomUUID())
      await recover(s)
    })
  }

  useEffect(() => {
    void boot()
    const sync = (event: StorageEvent) => {
      if (event.key === storageKey) location.reload()
    }
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) location.reload()
    }
    addEventListener('storage', sync)
    addEventListener('pageshow', restored)
    return () => {
      mounted.current = false
      observer.current?.abort()
      removeEventListener('storage', sync)
      removeEventListener('pageshow', restored)
    }
  }, [])

  function mutate(fn: (write: Mutation) => Promise<Op>, label = 'Сохраняем…') {
    if (!session || !view) return
    const signal = live.signal
    return run(label, async () => {
      const write = { key: crypto.randomUUID(), csrf: session.csrf, version: view.version }
      remember(session, view.enrollmentId, write.key)
      const receipt = await send(api, write, fn, async () => {
        setBusy('Сверяем ответ…')
        await wait()
      })
      live.bind(receipt.operationId, signal)
      await load(session, view.enrollmentId, receipt)
    })
  }

  useEffect(() => {
    if (!view || !current || current.shown || view.paused || view.pendingOperation || blocked || error) return
    let frame = 0
    const shown = () => {
      const card = document.getElementById('presentation')?.getBoundingClientRect()
      if (
        document.visibilityState === 'visible' &&
        card &&
        card.height > 0 &&
        card.top >= 0 &&
        card.bottom <= innerHeight &&
        card.left >= 0 &&
        card.right <= innerWidth
      ) {
        void mutate(
          (w) =>
            api.ack(
              view.enrollmentId,
              current.deliveryId,
              {
                status: 'shown',
                attemptId: current.attemptId,
                digest: current.digest,
              },
              w,
            ),
          'Открываем задание…',
        )
      }
    }
    const schedule = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(shown)
      })
    }
    const card = document.getElementById('presentation')
    if (card && card.getBoundingClientRect().top < 0) card.scrollIntoView({ block: 'center' })
    schedule()
    window.addEventListener('scroll', schedule, true)
    window.addEventListener('resize', schedule)
    document.addEventListener('visibilitychange', schedule)
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('visibilitychange', schedule)
      window.removeEventListener('scroll', schedule, true)
      window.removeEventListener('resize', schedule)
    }
  }, [view, blocked, error])

  function action(action: DTO['Action']['action'], text?: string) {
    if (!view || !has(action)) return
    if (action === 'repeat' || action === 'hint' || action === 'explain') live.beginHelp()
    else {
      live.cancel()
      live.stop?.()
    }
    void mutate((w) =>
        api.action(
          view.enrollmentId,
          {
            action,
            activity: current?.activity,
            attemptId: current?.attemptId,
            text,
          },
          w,
        ),
      )
  }

  function open(course: DTO['Course']) {
    if (!session) return
    void run('Открываем занятие…', async () => {
      checkCapabilities(course)
      let id = course.enrollmentId
      if (!id) {
        const key = crypto.randomUUID()
        remember(session, undefined, key)
        id = (
          await api.enroll({ course: course.course, edition: course.edition }, { key, csrf: session.csrf })
        ).enrollmentId
      }
      await load(session, id)
    })
  }

  const goalTitle = (id: string) => progress?.goals.find((g) => g.id === id)?.title ?? id
  const latest = progress?.attempts.at(-1)
  const finalAnswer = latest?.state === 'confirmed' ? latest.answer : undefined
  const courseTitle = catalog.find((c) => c.editionId === view?.editionId)?.title
  const feedback = (r: DTO['Result']) => (
    <div className="feedback">
      <strong>{r.reason}</strong>
      {Object.entries(r.criteria).map(([id, value]) => (
        <p key={id}>
          {goalTitle(id)} ·{' '}
          {r.credit.includes(id)
            ? 'Зачтено'
            : value === 'met'
              ? 'Верно, без зачёта'
              : value === 'retry'
                ? 'Повторить'
                : 'Недостаточно данных'}
        </p>
      ))}
      {r.assistance !== 'none' && <small>С помощью преподавателя</small>}
    </div>
  )

  return (
    <>
      <header>
        <div className="brand">
          <Sparkles fill="#ffc456" />
          Persea <span>Курсы</span>
        </div>
        {session && (
          <button
            disabled={!!busy}
            onClick={() =>
              run('Выходим…', async () => {
                await api.logout(session.csrf)
                reset()
                localStorage.setItem(storageKey, crypto.randomUUID())
              })
            }
          >
            <LogOut />
            Выйти
          </button>
        )}
      </header>
      <main>
        <div className="notice" role="status" data-testid="lesson-status">
          {slow && <div data-testid="check-delay">
            Проверка занимает больше времени. Можно дождаться результата или выйти.
            <button onClick={() => {
              observer.current?.abort()
              live.toggle(false)
              update()
            }}>Выйти из занятия</button>
          </div>}
          {busy && !slow && (
            <span>
              <i />
              {busy}
            </span>
          )}
          {error && (
            <div>
              {error}{' '}
              <button disabled={!!busy} onClick={() => boot()}>
                Обновить
              </button>
            </div>
          )}
        </div>
        {!session && !busy && (
          <section className="hero">
            <div>
              <small>Личный кабинет</small>
              <h1>Добро пожаловать</h1>
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void boot(String(new FormData(e.currentTarget).get('token')).trim())
                }}
              >
                <label>
                  Ключ доступа
                  <input
                    type="password"
                    autoComplete="off"
                    required
                    name="token"
                    placeholder="Введите ключ"
                  />
                </label>
                <button className="primary">
                  Войти <ArrowRight />
                </button>
              </form>
            </div>
            <Art />
          </section>
        )}
        {session && !view && (
          <>
            <section className="hero">
              <div>
                <small>Каталог</small>
                <h1>Мои курсы</h1>
                <p>Выберите курс, чтобы начать или продолжить занятие.</p>
              </div>
              <Art />
            </section>
            <div className="courses">
              {!busy && !catalog.length && <p>Пока нет доступных курсов.</p>}
              {catalog.map((c) => (
                <button className="course" key={c.editionId} onClick={() => open(c)} disabled={!!busy}>
                  <BookOpen />
                  <div>
                    <small>Редакция {c.edition}</small>
                    <h2>{c.title}</h2>
                  </div>
                  <b>
                    {c.enrollmentId ? 'Продолжить' : 'Открыть'}
                    <ArrowRight />
                  </b>
                </button>
              ))}
            </div>
          </>
        )}
        {session && view && (
          <>
            <nav>
              <button disabled={!!busy} onClick={() => run('Открываем каталог…', () => list(session))}>
                <ArrowLeft />
                Все курсы
              </button>
              {courseTitle && <span>{courseTitle}</span>}
              {has('pause') && (
                <button disabled={blocked} onClick={() => action('pause')}>
                  <Pause />
                  Пауза
                </button>
              )}
            </nav>
            <div className="workspace">
              <section className="lesson" aria-busy={!!busy}>
                <small>
                  Редакция {view.edition} · {view.scene || 'Занятие'}
                </small>
                {view.paused ? (
                  <h1>Занятие на паузе</h1>
                ) : current ? (
                  <>
                    <div id="presentation">
                      <h1 id="prompt">{current.prompt}</h1>
                      <div className="cue">
                        <Coffee />
                        <div>
                          <small>{current.role || 'Преподаватель'}</small>
                          <p>{current.cue}</p>
                        </div>
                      </div>
                      {current.explanation && <p className="help">{current.explanation}</p>}
                      {current.assistance !== 'none' && (
                        <p className="help">
                          С подсказкой · Самостоятельный зачёт потребует нового задания.
                          {current.hint && <strong>{current.hint}</strong>}
                        </p>
                      )}
                    </div>
                    <div className="tools">
                      <button
                        disabled={blocked}
                        onClick={() =>
                          material
                            ? setMaterial('')
                            : run('Читаем материал…', async () => {
                                const data = await api.material(view.editionId, current.source)
                                await verify(session)
                                setMaterial(data.text)
                              })
                        }
                      >
                        <BookOpen />
                        {material ? 'Скрыть' : 'Материал'}
                      </button>
                      {has('repeat') && (
                        <button disabled={blocked} onClick={() => action('repeat')}>
                          <RotateCcw />
                          Повторить
                        </button>
                      )}
                      {has('explain') && (
                        <button disabled={blocked} onClick={() => setQuestion(!question)}>
                          <MessageCircleQuestion />
                          Объяснить
                        </button>
                      )}
                      {has('hint') && (
                        <button disabled={blocked} onClick={() => action('hint')}>
                          <Lightbulb />
                          Подсказка
                        </button>
                      )}
                    </div>
                    {material && <p className="help">{material}</p>}
                    {question && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault()
                          action(
                            'explain',
                            String(new FormData(e.currentTarget).get('question')).trim() || undefined,
                          )
                          setQuestion(false)
                        }}
                      >
                        <input
                          name="question"
                          aria-label="Вопрос"
                          placeholder="Что пояснить? Можно оставить пустым"
                        />
                        <button disabled={blocked}>Спросить</button>
                      </form>
                    )}
                  </>
                ) : (
                  <>
                    <h1>
                      {has('start')
                        ? 'Начнём занятие?'
                        : view.pendingOperation
                          ? 'Ждём подтверждение'
                          : has('next')
                            ? 'Результат попытки'
                            : view.state === 'completed'
                              ? 'Курс завершён'
                              : view.state === 'requires_review'
                                ? 'Нужна новая проверка'
                                : 'Итоги занятия'}
                    </h1>
                    {view.feedback && feedback(view.feedback)}
                    {view.state === 'completed' && (
                      <>
                        <p>Вы прошли задания курса. Результат относится только к этим упражнениям.</p>
                        {finalAnswer && (
                          <div className="help">
                            Ваш ответ
                            <strong>{finalAnswer}</strong>
                          </div>
                        )}
                      </>
                    )}
                    {view.next?.goal && <p>Дальше · {goalTitle(view.next.goal)}</p>}
                    {view.next?.reason && <p>{view.next.reason}</p>}
                  </>
                )}
                <Practice
                  key={session.sessionId + '/' + view.enrollmentId}
                  live={live}
                  capabilities={(caps) => {
                    canWait.current = !!caps?.wait
                    setHasFeedback(!!caps?.feedback && caps.protocols.includes('course.v2'))
                  }}
                  accepted={progress?.version === view.version ? progress.accepted : undefined}
                  attempt={!current && view.feedback ? progress?.attempts.at(-1) : undefined}
                  session={session}
                  view={view}
                  blocked={blocked}
                  mutate={mutate}
                  sync={(receipt) => void run('Сверяем состояние…', () => load(session, view.enrollmentId, receipt))}
                  invalid={() => void boot()}
                />
                {has('start') && (
                  <button disabled={blocked} className="primary" onClick={() => action('start')}>
                    Начать <ArrowRight />
                  </button>
                )}
                {has('resume') && (
                  <button disabled={blocked} className="primary" onClick={() => action('resume')}>
                    Продолжить <ArrowRight />
                  </button>
                )}
                {has('next') && (
                  <button disabled={blocked} className="primary" onClick={() => action('next')}>
                    Дальше <ArrowRight />
                  </button>
                )}
              </section>
              <aside>
                <small>Цели курса</small>
                {progress?.goals.map((g) => (
                  <div className="goal" key={g.id}>
                    {['met', 'mastered', 'confirmed', 'achieved', 'completed'].includes(g.state) ? (
                      <CircleCheck />
                    ) : (
                      <Circle />
                    )}
                    <div>
                      {g.title}
                      {current?.goals.includes(g.id) && <em>Сейчас</em>}
                      {g.dueAt && <p>Повторить {new Date(g.dueAt).toLocaleDateString('ru')}</p>}
                    </div>
                  </div>
                ))}
                <h3>История · {progress?.attempts.length}</h3>
                {progress?.attempts
                  .slice()
                  .reverse()
                  .map((a) => (
                    <details key={a.attemptId}>
                      <summary>
                        {a.state === 'skipped'
                          ? 'Пропуск'
                          : a.state === 'invalidated'
                            ? 'Отменено'
                            : a.state === 'replaced'
                              ? 'Заменено'
                              : a.result?.credit.length
                                ? 'Зачёт'
                                : a.result
                                  ? 'Практика'
                                  : 'Попытка'}{' '}
                        · {a.activity}
                      </summary>
                      {a.answer && <p>{a.answer}</p>}
                      {a.answer && a.state === 'confirmed' && !current && (
                        <form
                          onSubmit={(event) => {
                            event.preventDefault()
                            const reason = String(new FormData(event.currentTarget).get('reason')).trim()
                            if (!reason) return
                            live.cancel()
                            live.stop?.()
                            void mutate((w) =>
                                lessonApi(view.enrollmentId).review(
                                  { attemptId: a.attemptId, revision: a.revision, reason },
                                  w,
                                ),
                              )
                          }}
                        >
                          <label>
                            Что распознано неверно?
                            <input name="reason" required />
                          </label>
                          <button disabled={blocked}>Запросить пересмотр</button>
                        </form>
                      )}
                      {a.result && feedback(a.result)}
                      {hasFeedback && a.operationId && a.result && !view.paused &&
                        ['confirmed', 'skipped'].includes(a.state) && (
                          <button data-testid="history-replay" disabled={blocked}
                            onClick={() => live.replay?.(a)}>Озвучить эту попытку</button>
                        )}
                    </details>
                  ))}
              </aside>
            </div>
          </>
        )}
      </main>
    </>
  )
}

createRoot(document.getElementById('root')!).render(new URLSearchParams(location.search).has('learning') ? <Learning /> : <App />)
