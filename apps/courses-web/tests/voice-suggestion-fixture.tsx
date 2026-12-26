import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import CourseVoice from '../src/CourseVoice'

function Fixture() {
  const [result, setResult] = useState('')
  const part = new URLSearchParams(location.search).get('part') || 'criterion:stop'
  const draft = { id: 'transcript', callId: 'call', turnId: 'turn', text: 'С одной до двух секунд',
    uncertain: false, purpose: 'answer', suggestedText: 'От 1 до 2 с', suggestedPartId: 'stop' }
  return <><CourseVoice scope="fixture" part={part} speeches={[]} canRecord
    issue={async () => { throw Error('No microphone in fixture') }}
    restore={async () => ({ draft })}
    onUse={(text, original, edited) => setResult(JSON.stringify({ text, original: original.text, edited }))}/>
    <output>{result}</output></>
}
createRoot(document.getElementById('root')!).render(<Fixture/>)
