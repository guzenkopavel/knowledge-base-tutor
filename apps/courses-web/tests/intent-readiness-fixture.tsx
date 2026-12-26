import { createRoot } from 'react-dom/client'
import IntentWorkspace from '../src/IntentWorkspace'
createRoot(document.getElementById('root')!).render(<IntentWorkspace course="mobile-appsec"
  edition="edition" teacher="teacher" csrf="fixture" account="fixture"
  onOpen={() => {}} onGeneral={() => {}} onClose={() => {}}/>)
