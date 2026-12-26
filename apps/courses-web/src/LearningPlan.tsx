import { useEffect, useRef, useState } from 'react'
import { learning, LearningFailure, type LearningDTO } from '@persea/courses-contracts'

type Props = { csrf: string; onRefresh: () => void; onOpen: (id: string) => void }
type Schedule = LearningDTO['Schedule']
type Change = LearningDTO['PlanChange']
type Slot = LearningDTO['PlanWindow']
const states = {
  assigned: 'Назначено',
  draft: 'Черновик',
  waiting: 'На проверке',
  correction: 'Исправление',
  complete: 'Проверено',
  review: 'Повторение',
  lesson: 'Занятие',
}
const date = (stamp: string, zone: string) =>
  new Date(stamp).toLocaleString('ru-RU', {
    timeZone: zone,
    dateStyle: 'medium',
    timeStyle: 'short',
  })
const panel = {
  border: '1px solid var(--line)',
  borderRadius: 16,
  padding: 16,
  background: 'var(--paper)',
  marginBlock: 16,
} as const
function settings(s: Schedule) {
  const { timezone, dailyLimit, windows, postponed } = s
  return { timezone, dailyLimit, windows, postponed }
}

export default function LearningPlan({ csrf, onRefresh, onOpen }: Props) {
  const [data, display] = useState<Schedule>()
  const [edit, update] = useState<Change>()
  const [notice, tell] = useState('')
  const [working, lock] = useState(false)
  const [revision, refresh] = useState(0)
  const [removed, restore] = useState<Slot[]>([])
  const windowsPanel = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    let active = true
    learning('plan', {})
      .then((value) => {
        if (active) {
          display(value)
          update(settings(value))
        }
      })
      .catch(() => {
        if (active) tell('Не удалось загрузить план. Обновите список занятий.')
      })
    return () => {
      active = false
    }
  }, [revision, csrf])
  async function save(change: Change) {
    if (!data || working) return
    tell('')
    lock(true)
    const key = crypto.randomUUID()
    try {
      const receipt = await learning('schedule', {}, change, {
        key,
        csrf,
        version: data.version,
      }).catch((error) => {
        if (error instanceof LearningFailure && error.code === 'unknown')
          return learning('operation', { key })
        throw error
      })
      if (receipt.state !== 'confirmed') throw new Error()
      const next = await learning('plan', {})
      display(next)
      update(settings(next))
      tell('План обновлён.')
    } catch {
      tell('Проверьте время и часовой пояс. Обновите план перед повторной попыткой.')
    } finally {
      lock(false)
    }
  }
  if (!data || !edit)
    return (
      <p role="status">
        {notice || 'Загружаем план…'}
        {notice && (
          <button type="button" onClick={onRefresh}>
            К курсам
          </button>
        )}
      </p>
    )
  function changeSlot(i: number, patch: Partial<Slot>) {
    update(
      (prev) =>
        prev && {
          ...prev,
          windows: prev.windows.map((w, index) => (index === i ? { ...w, ...patch } : w)),
        },
    )
  }
  return (
    <section aria-label="План занятий">
      <h2>План занятий</h2>
      <div className="lc-row">
        <strong>
          Запланировано {data.scheduled} из {data.available} мин
        </strong>
        {data.deficit > 0 && <b role="alert">Не хватает {data.deficit} мин</b>}
        <button type="button" onClick={() => refresh((n) => n + 1)} disabled={working}>
          Обновить
        </button>
      </div>
      <p>
        {data.timezone} · отдых с {data.rest[0]} до {data.rest[1]}
      </p>
      {data.conflicts.map((s, i) => (
        <p key={i} role="alert">
          {s}
        </p>
      ))}
      <div role="status">{notice}</div>
      <details style={panel} ref={windowsPanel}>
        <summary style={{ cursor: 'pointer' }}>Свободное время и устройства</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void save(edit)
          }}
        >
          <fieldset disabled={working} style={{ minWidth: 0 }}>
            <div className="lc-row">
              <label>
                Часовой пояс{' '}
                <input
                  value={edit.timezone}
                  required
                  onChange={(e) => update({ ...edit, timezone: e.target.value })}
                />
              </label>
              <label>
                Минут в день{' '}
                <input
                  type="number"
                  min={0}
                  max={1440}
                  required
                  value={edit.dailyLimit}
                  onChange={(e) => update({ ...edit, dailyLimit: Number(e.target.value) })}
                />
              </label>
            </div>
            <p>
              Для каждого окна укажите местное время со смещением от UTC. Например,
              2027-01-12T18:00+03:00.
            </p>
            {edit.windows.map((w, i) => (
              <div className="lc-row" key={i} style={{ marginBlock: 12 }}>
                <label>
                  Начало{' '}
                  <input
                    required
                    value={w.start}
                    onChange={(e) => changeSlot(i, { start: e.target.value })}
                  />
                </label>
                <label>
                  Минут{' '}
                  <input
                    type="number"
                    min={1}
                    max={1440}
                    required
                    value={w.minutes}
                    onChange={(e) => changeSlot(i, { minutes: Number(e.target.value) })}
                  />
                </label>
                <label>
                  Устройство{' '}
                  <select
                    value={w.modes?.join(',')}
                    onChange={(e) =>
                      changeSlot(i, { modes: e.target.value.split(',') as Slot['modes'] })
                    }
                  >
                    <option value="voice">Только голос</option>
                    <option value="screen">Экран</option>
                    <option value="voice,screen">Голос и экран</option>
                  </select>
                </label>
                <button
                  type="button"
                  onClick={() => {
                    restore([...removed, w])
                    update({ ...edit, windows: edit.windows.filter((_, index) => i !== index) })
                  }}
                >
                  Убрать окно
                </button>
              </div>
            ))}
            <div className="lc-row">
              {removed.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    update({ ...edit, windows: [...edit.windows, removed.at(-1)!] })
                    restore(removed.slice(0, -1))
                  }}
                >
                  Вернуть окно
                </button>
              )}
              <button
                type="button"
                onClick={() =>
                  update({
                    ...edit,
                    windows: [...edit.windows, { start: '', minutes: 30, modes: ['screen'] }],
                  })
                }
              >
                Добавить окно
              </button>
              <button type="submit" className="primary">
                Пересчитать план
              </button>
            </div>
          </fieldset>
        </form>
      </details>
      {!data.items.length && <p>После зачисления здесь появятся предстоящие занятия.</p>}
      {data.items.map((item) => {
        const postponed = data.postponed.includes(item.id)
        return (
          <article key={item.id} style={panel}>
            <small>
              {states[item.state]} ·{' '}
              {item.requiredCapabilities.includes('screen') ? 'Нужен экран' : 'Можно голосом'}
            </small>
            <h3>{item.title}</h3>
            <p>{item.description}</p>
            {item.minutes > 0 && <strong>{item.minutes} мин</strong>}
            <dl className="lc-dates">
              <div><dt>Окно в плане</dt><dd>{item.start ? date(item.start, data.timezone) :
                postponed ? 'Пропущено по выбору' : 'Не назначено'}</dd></div>
              {item.nativeReviewAt && <div><dt>Повторение DeepTutor</dt>
                <dd>{date(item.nativeReviewAt, data.timezone)}</dd></div>}
              {item.deadlineAt && <div><dt>Срок сдачи</dt><dd>{date(item.deadlineAt, data.timezone)}</dd></div>}
              {item.decisionExpiresAt && <div><dt>Подтверждение действует до</dt>
                <dd>{date(item.decisionExpiresAt, data.timezone)}</dd></div>}
              {item.due && !item.nativeReviewAt && !item.deadlineAt && !item.decisionExpiresAt &&
                <div><dt>{item.source}</dt><dd>{date(item.due, data.timezone)}</dd></div>}
            </dl>
            <p>{item.reason}</p>
            {item.decisions.length > 0 && (
              <details>
                <summary>Основания</summary>
                <ul>
                  {item.decisions.map((id) => (
                    <li key={id}>{id}</li>
                  ))}
                </ul>
              </details>
            )}
            <div className="lc-row">
              {item.enrollmentIds.map((id, index) => (
                <button type="button" key={id} onClick={() => onOpen(id)}>
                  Открыть курс {item.enrollmentIds.length > 1 ? index + 1 : ''}
                </button>
              ))}
              {item.minutes > 0 && (
                <button
                  type="button"
                  disabled={working}
                  onClick={() =>
                    void save({
                      ...settings(data),
                      postponed: postponed
                        ? data.postponed.filter((k) => k !== item.id)
                        : [...data.postponed, item.id],
                    })
                  }
                >
                  {postponed ? 'Вернуть в план' : item.state === 'review' ? 'Пропустить рекомендацию' : 'Отложить'}
                </button>
              )}
              {item.minutes > 0 && !postponed && <button type="button" onClick={() => {
                if (windowsPanel.current) {
                  windowsPanel.current.open = true
                  windowsPanel.current.scrollIntoView({ block: 'start' })
                }
              }}>Изменить окна</button>}
            </div>
          </article>
        )
      })}
    </section>
  )
}
