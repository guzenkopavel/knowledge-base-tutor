import { useEffect, useState } from 'react'
import { learning, type LearningDTO as D } from '@persea/courses-contracts'

export default function MeetingTeacherControl({ id, teachers, pending, onChange }: {
  id: string
  teachers: D['Teacher'][]
  pending: boolean
  onChange: (teacherId: string) => Promise<void>
}) {
  const [current, setCurrent] = useState<string>()
  const [selected, setSelected] = useState('')
  const [unavailable, setUnavailable] = useState(false)
  const [revision, reload] = useState(0)
  useEffect(() => {
    let active = true
    setCurrent(undefined); setSelected(''); setUnavailable(false)
    void learning('progress', {}).then(progress => {
      if (!active) return
      const course = progress.courses.find(c => c.enrollmentId === id)
      if (!course) { setUnavailable(true); return }
      setCurrent(course.teacherId)
    }).catch(() => { if (active) setUnavailable(true) })
    return () => { active = false }
  }, [id, revision])
  if (unavailable) return <p role="status">Список преподавателей сейчас недоступен.</p>
  if (!current) return null
  const alternatives = teachers.filter(t => t.id !== current)
  if (!alternatives.length) return null
  return <section aria-label="Смена преподавателя">
    <p>Текущий преподаватель · {teachers.find(t => t.id === current)?.name || 'Преподаватель'}</p>
    <label>Новый преподаватель <select value={selected} disabled={pending}
      onChange={e => setSelected(e.target.value)}>
      <option value="">Выберите преподавателя</option>
      {alternatives.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
    </select></label>
    <button type="button" disabled={pending || !alternatives.some(t => t.id === selected)}
      onClick={() => { void onChange(selected).then(() => reload(n => n + 1)) }}>Сменить преподавателя</button>
  </section>
}
