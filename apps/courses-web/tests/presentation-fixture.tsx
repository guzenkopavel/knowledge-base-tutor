import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import PresentationSurface, { type Presentation, type Command, type Address } from '../src/PresentationSurface'
import '../src/style.css'
import '../src/learning.css'

declare global {
  interface Window {
    presentationAssemblies: Record<string, Presentation['public']>
    presentationEvents: { type: string; part?: string; address?: Address; revision: number; command?: string; time?: number }[]
    failPresentation?: boolean
    failPresentationControl?: boolean
  }
}
window.presentationEvents = []
const name = new URLSearchParams(location.search).get('name') || 'physics.compare@1/G9@1'
const source = name === 'neutral/A-17'
  ? { ...window.presentationAssemblies['appsec.compare@1/A-17@1'], template: 'appsec.timeline@1' }
  : window.presentationAssemblies[name]
const isCase = source.data.kind === 'case.events'
const target = isCase ? { event: 'other' } : new URLSearchParams(location.search).has('interval')
  ? { interval: [0, 5] } : { time: 5 }
const requiredParts = isCase ? name === 'neutral/A-17' ? ['timeline', 'before'] : ['timeline', 'before', 'after'] :
  source.template === 'physics.ruler@1' ? ['ruler'] : ['position', 'distance']

function Fixture() {
  const [p, setP] = useState<Presentation>({
    id: 'fixture', version: 'fixture-version', revision: 1, actionId: 'action',
    status: 'queued', shownParts: [], requiredParts, address: target, public: source,
    control: { parts: [], address: target, controller: 'teacher', open: true, offerControl: true,
      teacherMarks: [], selection: null, comparison: [], position: isCase ? 0 : 5,
      playing: new URLSearchParams(location.search).has('teacherplay'),
      startedAt: null, motion: false, deviceVersion: 1, serverTime: 0, rate: 1 },
  })
  useEffect(() => {
    const teacher = () => setP(old => ({ ...old, revision: old.revision + 1,
      control: { ...old.control, teacherMarks: [{ id: 'mark-3', kind: 'annotate',
        addresses: [{ time: 3 }], label: 'Проверить этот момент' }] } }))
    window.addEventListener('fixture-teacher-mark', teacher)
    return () => window.removeEventListener('fixture-teacher-mark', teacher)
  }, [])
  async function control(value: Command, revision: number) {
    if (revision !== p.revision || window.failPresentationControl) {
      window.failPresentationControl = false; throw Error('conflict')
    }
    window.presentationEvents.push({ type: 'control', command: value.type,
      time: value.type === 'pause' ? value.time : undefined, address: value.type === 'seek' ?
      { time: value.time } : value.type === 'select' ? value.address || undefined : undefined, revision })
    if (value.type === 'pause' && new URLSearchParams(location.search).has('lag'))
      await new Promise(resolve => setTimeout(resolve, 2500))
    setP(old => {
      const control = { ...old.control }
      if (value.type === 'take_control') Object.assign(control, { controller: 'learner', parts: requiredParts })
      if (value.type === 'return_control') control.controller = 'teacher'
      if (value.type === 'seek') { control.position = value.time; control.address = { time: value.time } }
      if (value.type === 'select') control.selection = value.address
      if (value.type === 'device') { control.motion = value.motion; control.deviceVersion++ }
      if (value.type === 'rate') control.rate = value.rate
      if (value.type === 'play') {
        control.playing = true
        // A delayed server snapshot may already be far ahead when it arrives.
        if (new URLSearchParams(location.search).has('lag')) control.position = 5
      }
      if (value.type === 'pause') {
        control.playing = false
        if (value.time !== undefined) control.position = value.time
      }
      return { ...old, revision: old.revision + 1, control }
    })
  }
  async function shown(part: string, address: Address, revision: number) {
    if (window.failPresentation) { window.failPresentation = false; return false }
    window.presentationEvents.push({ type: 'shown', part, address, revision })
    return true
  }
  return <main className="lc"><div id="visibility-host">
    <PresentationSurface presentation={p} onControl={control} onShown={shown}
      onHelp={revision => window.presentationEvents.push({ type: 'help', revision })}/>
  </div></main>
}
createRoot(document.getElementById('root')!).render(<Fixture/>)
