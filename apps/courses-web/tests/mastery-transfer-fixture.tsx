import { createRoot } from 'react-dom/client'
import MasteryTransferPanel from '../src/MasteryTransferPanel'
createRoot(document.getElementById('root')!).render(
  <MasteryTransferPanel id="fixture" account="fixture" csrf="fixture" refresh={async () => {}}/>,
)
