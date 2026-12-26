import { createRoot } from 'react-dom/client'
import PersonalChanges from '../src/PersonalChanges'
createRoot(document.getElementById('root')!).render(<PersonalChanges id="enrollment" csrf="fixture"
  account="fixture" stateRevision="2" onApplied={() => {}}/>)
