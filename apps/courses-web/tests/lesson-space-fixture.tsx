import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import LessonSpace, { type SpaceOperation, type SpaceState, type SpaceWork } from '../src/LessonSpace'
import '../src/style.css'

const kind = new URLSearchParams(location.search).get('kind') as 'text' | 'ruler' | 'graph'
const points = [{ time: 0, position: 0 }, { time: 2, position: 6 }, { time: 4, position: 6 }, { time: 6, position: 2 }]
const rows = [
  { id: 'create', text: 'Анна создаёт А-17 без сети' },
  { id: 'other', text: 'Борис открывает разрешённую офлайн-сессию' },
  { id: 'return', text: 'После выхода Бориса снова входит Анна' },
]
function Fixture() {
  const [state, setState] = useState<SpaceState>({
    id: 'fixture', revision: 1, resourceId: 'fixture-resource', resourceVersion: '1',
    kind, view: kind === 'text' ? 'text' : kind === 'ruler' ? 'ruler' : 'coordinate',
    position: kind === 'text' ? null : 0, selection: null, controller: 'learner',
    workRevision: 1, work: { entries: {}, selections: [] }, playing: false, rate: 1, reducedMotion: false,
    resource: { id: 'fixture-resource', version: '1', kind,
      ...(kind === 'text' ? { rows } : { points, views: kind === 'graph' ? ['coordinate', 'distance'] : ['ruler'] }) },
  })
  const [events, log] = useState<string[]>([])
  const record = (event: string) => log(old => [...old, event])
  async function operation(op: SpaceOperation) {
    record(op.type)
    setState(old => {
      const next = { ...old, revision: old.revision + 1, playing: false }
      if (op.type === 'seek') next.position = op.time
      if (op.type === 'step') {
        const t = old.position || 0
        next.position = op.direction === 1 ? points.find(p => p.time > t)?.time ?? 6
          : [...points].reverse().find(p => p.time < t)?.time ?? 0
      }
      if (op.type === 'play') next.playing = true
      if (op.type === 'view') next.view = op.view
      if (op.type === 'select') next.selection = op.selection
      if (op.type === 'control') next.controller = op.owner
      if (op.type === 'rate') next.rate = op.rate
      if (op.type === 'motion') next.reducedMotion = op.reduced
      return next
    })
  }
  async function save(work: SpaceWork) {
    record('save')
    setState(old => ({ ...old, work, workRevision: old.workRevision + 1, revision: old.revision + 1 }))
  }
  return <main><LessonSpace state={state} canSubmit fields={[{ id: 'answer', label: 'Объяснение' }]}
    onOperation={operation} onVisible={() => {}} onSave={save}
    onSubmit={async () => { record('submit') }} onHelp={() => record('help')}/>
    <output data-testid="events">{events.join(',')}</output>
    <output data-testid="selection">{JSON.stringify(state.selection)}</output>
  </main>
}
createRoot(document.getElementById('root')!).render(<Fixture/>)
