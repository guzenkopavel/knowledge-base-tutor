import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO } from '@persea/courses-contracts'

type Props = {
  author?: boolean
  course: string
  teacher: string
  csrf: string
  masterySupported: boolean
  onOpen: (id: string) => void
  onClose: () => void
}
type Origin = LearningDTO['Preview']['origin']
type Route = { id: string; draft: LearningDTO['DraftReport'] }
const capabilities = ['appsec.v1', 'motion.v1', 'text', 'graph', 'ruler', 'table', 'distance-graph']
const materialStatus = { ready: 'Готово', incomplete: 'Не завершено', failed: 'Ошибка', pending: 'В работе' }
const defaults: Record<string, string> = {
  'physics-intro': 'Научиться находить остановку и полный путь по линейке',
  'physics-9': 'Объяснить движение и возвращение по графику координаты',
  'mobile-appsec': 'Подготовить требования для общего планшета при смене сотрудников',
}

async function send(
  action: 'preview' | 'enroll',
  body: LearningDTO['Preview'] | LearningDTO['Enroll'],
  csrf: string,
  version: number,
) {
  const key = crypto.randomUUID()
  const options = { csrf, version, key }
  try {
    return action === 'preview'
      ? await learning('preview', {}, body as LearningDTO['Preview'], options)
      : await learning('enroll', {}, body as LearningDTO['Enroll'], options)
  } catch (error) {
    if (error instanceof LearningFailure && error.code === 'unknown')
      return learning('operation', { key })
    throw error
  }
}

export default function LearningPreview({
  course,
  teacher,
  csrf,
  masterySupported,
  onOpen,
  onClose,
  author = false,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [kind, choose] = useState<Origin['kind']>('request')
  const [catalog, setCatalog] = useState<LearningDTO['Catalog']>()
  const [progress, setProgress] = useState<LearningDTO['Progress']>()
  const [previous, select] = useState('')
  const [route, show] = useState<Route>()
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  const [retryKeys, setRetryKeys] = useState<Record<string, string>>({})
  useEffect(() => {
    const id = new URLSearchParams(location.search).get('preview')
    if (!id) return
    let active = true
    void learning('draftReport', { id }).then(draft => {
      if (active) show({ id, draft })
    }).catch(() => {
      if (active) tell('Не удалось восстановить предпросмотр. Проверьте доступ и обновите страницу.')
    })
    return () => { active = false }
  }, [course])
  useEffect(() => {
    const box = dialog.current
    box?.showModal()
    let active = true
    Promise.all([learning('catalog', {}), author ? undefined : learning('progress', {})])
      .then(([c, p]) => {
        if (active) {
          setCatalog(c)
          setProgress(p)
        }
      })
      .catch(() => {
        if (active) tell('Не удалось загрузить программы. Откройте окно ещё раз.')
      })
    return () => {
      active = false
      box?.close()
    }
  }, [author])
  const target = catalog?.courses.find((c) => c.description === course)
  const source = progress?.courses.find((c) => c.enrollmentId === previous)
  const matches = source?.comparisons.find((c) => c.editionId === target?.id)
  const routeId = route?.id
  const preparing = route?.draft.readiness?.blocks.some(b => b.status === 'pending') ?? false
  useEffect(() => {
    if (!routeId || !preparing) return
    let active = true
    const timer = setInterval(() => {
      void learning('draftReport', { id: routeId }).then(draft => {
        if (active) show(old => old?.id === routeId ? { id: routeId, draft } : old)
      }).catch(() => {
        if (active) tell('Не удалось обновить готовность материалов. Проверьте статус вручную.')
      })
    }, 3000)
    return () => { active = false; clearInterval(timer) }
  }, [routeId, preparing])
  async function refreshDraft() {
    if (!routeId) return
    const draft = await learning('draftReport', { id: routeId })
    show(old => old?.id === routeId ? { id: routeId, draft } : old)
  }
  async function retryBlock(blockId: string) {
    if (!route || busy) return
    const key = retryKeys[blockId] || crypto.randomUUID()
    setRetryKeys(old => ({ ...old, [blockId]: key }))
    setBusy(true)
    tell('')
    const clear = () => setRetryKeys(old => {
      const next = { ...old }
      delete next[blockId]
      return next
    })
    try {
      if (retryKeys[blockId]) await learning('operation', { key })
      else await learning('retryDraft', { id: route.id }, { blockId },
        { key, csrf, version: route.draft.version })
      clear()
      await refreshDraft()
    } catch (error) {
      if (!retryKeys[blockId] && error instanceof LearningFailure && error.status > 0 && error.code !== 'unknown') clear()
      tell('Проверьте статус запроса. Повторная подготовка не запущена автоматически.')
    } finally {
      setBusy(false)
    }
  }
  async function preview(form: FormData) {
    if (!target) return
    tell('')
    setBusy(true)
    show(undefined)
    setRetryKeys({})
    try {
      const origin: Origin =
        kind === 'template'
          ? { kind, editionId: target.id }
          : kind === 'import'
            ? {
                kind,
                sourceId: 'field-science',
                revision: 1,
                useApprovedAssessment: form.has('correct'),
              }
            : {
                kind,
                goal: String(form.get('goal')),
                platform: String(form.get('platform')),
                deadline: new Date(String(form.get('deadline'))).toISOString(),
                windows: [
                  {
                    start: new Date(String(form.get('start'))).toISOString(),
                    minutes: Number(form.get('minutes')),
                  },
                ],
                reading: form.has('read') ? ['ru', 'en'] : ['ru'],
                listening: form.has('listen') ? ['ru', 'en'] : ['ru'],
                answer: String(form.get('answer')),
              }
      const receipt = await send('preview', { course, origin }, csrf, 0)
      if (!receipt.resourceId || receipt.state !== 'confirmed') throw new Error()
      const id = receipt.resourceId
      show({ id, draft: await learning('draftReport', { id }) })
      const url = new URL(location.href)
      url.searchParams.set('course', course)
      url.searchParams.set('preview', id)
      history.replaceState(null, '', url)
    } catch {
      tell('Сверьте исходные данные и доступ к материалам. Предпросмотр пока недоступен.')
    } finally {
      setBusy(false)
    }
  }
  async function publish() {
    if (!author || !route?.draft.publishable || busy) return
    setBusy(true)
    tell('')
    const key = crypto.randomUUID()
    try {
      const receipt = await learning(
        'publish',
        {},
        { draftId: route.id, digest: route.draft.digest },
        { key, csrf, version: route.draft.version },
      ).catch((error) => {
        if (error instanceof LearningFailure && error.code === 'unknown')
          return learning('operation', { key })
        throw error
      })
      if (receipt.state !== 'confirmed' || !receipt.resourceId) throw new Error()
      show(undefined)
      tell(
        'Программа опубликована. Версия ' +
          receipt.version +
          '. Текущие занятия остаются в прежней редакции.',
      )
      setCatalog(await learning('catalog', {}))
    } catch {
      tell(
        'Проверьте последнюю опубликованную редакцию и доступность материалов перед повторным выпуском.',
      )
    } finally {
      setBusy(false)
    }
  }
  async function enroll() {
    if (!route?.draft.publishable || busy) return
    setBusy(true)
    tell('')
    try {
      const receipt = await send(
        'enroll',
        {
          editionId: route.id,
          teacherId: teacher,
          capabilities: [...capabilities, ...(masterySupported ? ['mastery.v1'] : [])],
          previousEnrollmentId: source?.enrollmentId ?? null,
        },
        csrf,
        source?.version ?? 0,
      )
      if (!receipt.resourceId || receipt.state !== 'confirmed') throw new Error()
      onOpen(receipt.resourceId)
    } catch {
      tell('Переход не подтверждён. Сверьте список зачислений и обновите предпросмотр.')
    } finally {
      setBusy(false)
    }
  }
  return (
    <dialog
      aria-labelledby="preview-title"
      ref={dialog}
      onCancel={onClose}
      style={{
        width: 'min(660px,94vw)',
        maxHeight: '88dvh',
        border: '1px solid var(--line)',
        borderRadius: 20,
        padding: 24,
        color: 'var(--ink)',
        background: 'var(--paper)',
      }}
    >
      <button type="button" style={{ float: 'right' }} onClick={onClose}>
        Закрыть
      </button>
      <h2 id="preview-title">Собрать маршрут</h2>
      <p>{target?.title}</p>
      <form
        onChange={() => {
          show(undefined)
          const url = new URL(location.href)
          url.searchParams.delete('preview')
          history.replaceState(null, '', url)
        }}
        onSubmit={(event) => {
          event.preventDefault()
          void preview(new FormData(event.currentTarget))
        }}
      >
        <fieldset
          disabled={busy || !target}
          style={{ border: 0, padding: 0, display: 'grid', gap: 12 }}
        >
          <label>
            Основа программы{' '}
            <select value={kind} onChange={(e) => choose(e.target.value as Origin['kind'])}>
              <option value="request">Моя цель</option>
              <option value="template">Готовая программа</option>
              {course === 'physics-9' && <option value="import">Внешняя программа</option>}
            </select>
          </label>
          {kind === 'import' && (
            <>
              <div>«Учебная лаборатория» · наблюдение, график и проверка</div>
              <label>
                <input name="correct" type="checkbox" /> Добавить разрешённую итоговую проверку
                вместо закрытого задания
              </label>
            </>
          )}
          {kind === 'request' && (
            <>
              <label>
                Цель{' '}
                <textarea
                  name="goal"
                  style={{ display: 'block', width: '100%' }}
                  required
                  defaultValue={defaults[course]}
                />
              </label>
              <label>
                Устройство{' '}
                <select name="platform">
                  <option value="mobile">Телефон или планшет</option>
                  <option value="web">Компьютер</option>
                </select>
              </label>
              <label>
                Начало{' '}
                <input
                  type="datetime-local"
                  name="start"
                  required
                  defaultValue="2027-01-11T14:00"
                />
              </label>
              <label>
                Свободно минут{' '}
                <input type="number" name="minutes" min={1} max={480} defaultValue={60} required />
              </label>
              <label>
                Срок{' '}
                <input
                  type="datetime-local"
                  name="deadline"
                  required
                  defaultValue="2027-01-12T20:00"
                />
              </label>
              <small>Местное время · {Intl.DateTimeFormat().resolvedOptions().timeZone}</small>
              <label>
                <input type="checkbox" name="read" defaultChecked /> Читаю материалы на английском
              </label>
              <label>
                <input type="checkbox" name="listen" /> Слушаю объяснения на английском
              </label>
              <label>
                Язык ответа{' '}
                <select name="answer">
                  <option value="ru">Русский</option>
                  <option value="en">Английский</option>
                </select>
              </label>
            </>
          )}
          {!author && (
            <label>
              Предыдущая программа{' '}
              <select value={previous} onChange={(e) => select(e.target.value)}>
                <option value="">Начать отдельно</option>
                {progress?.courses
                  .filter(
                    (c) =>
                      c.editionId === target?.id ||
                      c.comparisons.some((t) => t.editionId === target?.id),
                  )
                  .map((c) => (
                    <option value={c.enrollmentId} key={c.enrollmentId}>
                      {c.title} · {c.enrollmentId.slice(0, 6)}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <button type="submit">Показать программу</button>
        </fieldset>
      </form>
      <p role="status">{busy ? 'Проверяем программу…' : notice}</p>
      {route && (
        <section>
          <h3>{route.draft.title}</h3>
          {route.draft.readiness && <section aria-label="Готовность материалов">
            <h4>Готовность материалов</h4>
            <ul>{route.draft.readiness.blocks.map(b => <li key={b.id} data-block-id={b.id}>
              <strong>{b.title}</strong> · {materialStatus[b.status]} · {b.required ? 'Обязательно' : 'Дополнительно'}
              {b.reason && <p>{b.reason}</p>}
              {(b.retryable || retryKeys[b.id]) && <button type="button" disabled={busy}
                onClick={() => void retryBlock(b.id)}>
                {retryKeys[b.id] ? 'Проверить запрос' : 'Повторить этот блок'}
              </button>}
            </li>)}</ul>
            <button type="button" disabled={busy} onClick={() => {
              void refreshDraft().catch(() => tell('Не удалось обновить готовность материалов.'))
            }}>Обновить готовность</button>
          </section>}
          {matches && (
            <>
              <b>Что меняется</b>
              <ul>
                {matches.changed.map((t, i) => (
                  <li key={i}>{t}</li>
                ))}
              </ul>
              {matches.goals.map((g) => (
                <p key={g.requirementId}>
                  {g.title} · {g.nextStep}
                </p>
              ))}
            </>
          )}
          <ul>
            {route.draft.summary.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
          <details>
            <summary>Шаги и материалы</summary>
            <ol>
              {route.draft.items.map((step) => (
                <li key={step.id}>
                  {step.title} · {step.minutes} мин · {step.description}
                </li>
              ))}
            </ol>
          </details>
          {route.draft.gaps.map((gap, i) => (
            <p role="alert" key={i}>
              {gap}
            </p>
          ))}
          {source && <p>Открытая попытка сохранится в предыдущей программе.</p>}
          {author && route.draft.publishable && (
            <div>
              <p>
                Новая редакция станет доступна всем ученикам организации. Открытые занятия
                продолжатся без изменений.
              </p>
              <button type="button" disabled={busy} onClick={() => void publish()}>
                Опубликовать программу
              </button>
            </div>
          )}
          {!author && route.draft.publishable && (
            <button type="button" onClick={() => void enroll()} disabled={busy || !teacher}>
              {source ? 'Подтвердить переход' : 'Начать обучение'}
            </button>
          )}
        </section>
      )}
    </dialog>
  )
}
