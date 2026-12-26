import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import LessonAssembly, { type AssemblyGesture, type AssemblySelection, type AssemblyWork, type PublicAssembly } from '../src/LessonAssembly'
import '../src/style.css'

declare global { interface Window { fixtureAssemblies: Record<string, PublicAssembly> } }
const name = new URLSearchParams(location.search).get('name') || ''
function Fixture() {
  const [time, setTime] = useState(0), [selection, select] = useState<AssemblySelection>(null)
  const [reduced, reduce] = useState(false), [rate, speed] = useState<0.5 | 1>(1)
  const [playing, play] = useState(false), [owner, control] = useState<'learner' | 'teacher'>(
    new URLSearchParams(location.search).has('teacher') ? 'teacher' : 'learner')
  const [events, log] = useState<string[]>([])
  const [work, setWork] = useState<AssemblyWork>({})
  function gesture(g: AssemblyGesture) {
    log(old => [...old, g.type])
    if (g.type === 'time') setTime(g.time)
    if (g.type === 'event') select({ event: g.event })
    if (g.type === 'interval') select({ start: g.start, end: g.end })
    if (g.type === 'play' || g.type === 'pause') play(g.type === 'play')
    if (g.type === 'rate') speed(g.rate)
    if (g.type === 'motion') reduce(g.reduced)
    if (g.type === 'control') control(g.owner)
    if (g.type === 'step') setTime(t => Math.max(0, t + g.direction))
  }
  const assembly = window.fixtureAssemblies[name]
  return <main>{assembly && <LessonAssembly assembly={assembly} time={time} selection={selection}
    controller={owner} playing={playing} reducedMotion={reduced} rate={rate} onGesture={gesture}
    work={work} onWorkChange={value => { setWork(value); log(old => [...old, 'work']) }} onSubmit={() => log(old => [...old, 'submit'])}/>}
    <output data-testid="selection">{JSON.stringify(selection)}</output><output data-testid="events">{events.join(',')}</output>
    <output data-testid="work">{JSON.stringify(work)}</output>
  </main>
}
createRoot(document.getElementById('root')!).render(<Fixture/> )
