import { useEffect, useState } from 'react'
import { ArrowRight, CheckCircle2, CircleDashed } from 'lucide-react'
import { learning, LearningFailure, type LearningDTO } from '@persea/courses-contracts'

type Course = LearningDTO['CourseProgress']
type Props = { csrf: string; onRefresh: () => void; onOpen?: (id: string) => void; masterySupported?: boolean }
const capabilities = ['appsec.v1', 'motion.v1', 'text', 'graph', 'ruler', 'table', 'distance-graph']
const date = (value: string) =>
  new Date(value).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' })
const levels = {
  unobserved: 'Не проверено',
  incorrect: 'Ошибка',
  partial: 'Частично',
  complete: 'Выполнено',
}
const status = {
  current: 'Действует',
  superseded: 'Есть новое решение',
  revoked: 'Отозвано',
  disputed: 'Оспорено',
  expired: 'Срок истёк',
  repeat: 'Уже знакомый пример',
  assisted: 'С помощью',
  practice: 'Тренировка',
  uncertain: 'Нужно уточнение',
}
const modes = {
  training: 'Практика',
  assessment: 'Проверка',
  diagnostic: 'Входная проба',
  transfer: 'Перенос',
  review: 'Повторение',
}
const panel = {
  border: '1px solid var(--line)',
  borderRadius: 16,
  padding: '1rem',
  marginBlock: 14,
  background: 'var(--paper)',
  overflowWrap: 'anywhere',
} as const
const click = { cursor: 'pointer', paddingBlock: 6 } as const

function Trace({ item }: { item: LearningDTO['Proof'] }) {
  return (
    <li style={{ marginBlock: 12 }}>
      <b>
        {date(item.observed)} · {modes[item.mode]}
      </b>
      <div>
        {levels[item.level]} · {status[item.status]}
        {item.assistance.length ? ' · помощь — ' + item.assistance.join(', ') : ' · самостоятельно'}
      </div>
      <div>{item.reason}</div>
      <small>
        {item.variant} · {item.view} · метод {item.method}
        {item.expires && ' · срок до ' + date(item.expires)}
        <br />
        Предложено — {item.recommended.join(', ') || 'нет'} · показано —{' '}
        {item.shown.join(', ') || 'нет'}
        <br />
        Критерий {item.criterionId} v{item.criterionRevision} · попытка {item.attemptId} · работа{' '}
        {item.submissionId} · решение {item.observationId} v{item.decisionRevision}
      </small>
    </li>
  )
}

function Goals({ goals }: { goals: LearningDTO['GoalResult'][] }) {
  return (
    <>
      {goals.map((g) => (
        <details
          key={g.requirementId}
          style={{ borderTop: '1px solid var(--line)', paddingBlock: 8 }}
        >
          <summary style={click}>
            <strong>{g.title}</strong> · {g.confirmed ? 'Подтверждено' : 'Нужна проверка'}
          </summary>
          <small>
            {g.requirementId} v{g.requirementRevision} ·{' '}
            {g.mandatory ? 'Обязательно' : 'Дополнительно'} ·{' '}
            {g.evidence === 'single-work'
              ? 'Все действия в одной работе'
              : 'Можно собрать из разных работ'}
          </small>
          {g.criteria.map((skill) => (
            <div
              key={skill.criterionId}
              style={{
                marginBlock: 14,
                paddingInlineStart: 14,
                borderLeft: '3px solid ' + (skill.confirmed ? '#39855c' : '#cca557'),
              }}
            >
              {skill.confirmed ? <CheckCircle2 size={16} /> : <CircleDashed size={16} />}{' '}
              <b>{skill.action}</b>
              <div>
                {skill.criterionId} v{skill.criterionRevision} ·{' '}
                {skill.independent ? 'Самостоятельно' : 'Допустима помощь'} ·{' '}
                {skill.mandatory ? 'Обязательно' : 'Дополнительно'}
              </div>
              {skill.mapping.map((reason) => (
                <div key={reason}>{reason}</div>
              ))}
              <div>
                {skill.change}. {skill.nextStep}
              </div>
              {skill.history.length > 0 && (
                <details>
                  <summary style={click}>Пробы и решения ({skill.history.length})</summary>
                  <ol>
                    {skill.history.map((item) => (
                      <Trace item={item} key={item.observationId + '-' + item.decisionRevision} />
                    ))}
                  </ol>
                </details>
              )}
            </div>
          ))}
          <b>{g.nextStep}</b>
        </details>
      ))}
    </>
  )
}

export default function LearningProgress({ csrf, onRefresh, onOpen, masterySupported }: Props) {
  const [data, setData] = useState<LearningDTO['Progress']>()
  const [revision, reload] = useState(0)
  const [busy, setBusy] = useState(false)
  const [notice, tell] = useState('')
  useEffect(() => {
    let active = true
    learning('progress', {})
      .then((value) => {
        if (active) setData(value)
      })
      .catch(() => {
        if (active) tell('Сводка недоступна. Обновите данные.')
      })
    return () => {
      active = false
    }
  }, [csrf, revision])
  async function confirm(course: Course, editionId: string) {
    if (busy) return
    setBusy(true)
    tell('')
    const key = crypto.randomUUID()
    try {
      const result = await learning(
        'enroll',
        {},
        {
          previousEnrollmentId: course.enrollmentId,
          editionId,
          teacherId: course.teacherId,
          capabilities: [...capabilities, ...(masterySupported ? ['mastery.v1'] : [])],
        },
        { csrf, key, version: course.version },
      ).catch((error) => {
        if (error instanceof LearningFailure && error.code === 'unknown')
          return learning('operation', { key })
        throw error
      })
      if (result.state !== 'confirmed' || !result.resourceId) throw new Error('unconfirmed')
      tell('Новое зачисление создано. Предыдущая попытка сохранена.')
      reload((r) => r + 1)
      onRefresh()
      onOpen?.(result.resourceId)
    } catch {
      tell('Не удалось подтвердить переход. Сверьте актуальную программу и список зачислений.')
      reload((r) => r + 1)
      onRefresh()
    } finally {
      setBusy(false)
    }
  }
  return (
    <section aria-label="Прогресс обучения">
      <h2>Чему я научился</h2>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          tell('')
          reload((r) => r + 1)
        }}
      >
        Обновить
      </button>
      <div role="status">{notice || (!data ? 'Загружаем результаты…' : '')}</div>
      {data && (
        <p>
          На {date(data.asOf)} · самостоятельных работ с подтверждениями — {data.independentWorks}.
          Повторное использование одной работы учитывается один раз.
        </p>
      )}
      {data?.courses.length === 0 && (
        <p>После зачисления здесь появятся требования и результаты первых проб.</p>
      )}
      {data?.courses.map((c) => (
        <article key={c.enrollmentId} style={panel}>
          <h3>{c.title}</h3>
          <small>
            {c.context} · редакция {c.editionId.slice(0, 8)}
          </small>
          <p>
            {c.stage === 'complete' ? 'Маршрут завершён. ' : ''}Шагов с проверкой —{' '}
            {c.completedSteps} из {c.totalSteps}. {c.reason}
          </p>
          <b>
            Подтверждено целей — {c.goals.filter((g) => g.confirmed).length} из {c.goals.length}
          </b>
          <Goals goals={c.goals} />
          {c.comparisons.map((other) => (
            <details key={other.editionId} style={panel}>
              <summary style={click}>Сравнить с программой «{other.title}»</summary>
              <small>
                {other.context} · редакция {other.editionId.slice(0, 8)}
              </small>
              <p>
                <b>Изменения программы</b>
              </p>
              <ul>
                {other.changed.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
              <p>Что зачтётся при переходе</p>
              <Goals goals={other.goals} />
              {other.available ? (
                <>
                  <p>
                    При переходе откроется новое зачисление. Текущая попытка останется в своей
                    программе.
                  </p>
                  <button type="button" disabled={busy} onClick={() => confirm(c, other.editionId)}>
                    Подтвердить переход <ArrowRight size={16} />
                  </button>
                </>
              ) : (
                <p>
                  Переход пока недоступен. Проверьте состояние зачисления и наличие новых вариантов
                  заданий.
                </p>
              )}
            </details>
          ))}
        </article>
      ))}
    </section>
  )
}
