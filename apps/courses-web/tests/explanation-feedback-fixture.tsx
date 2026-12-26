import { createRoot } from 'react-dom/client'
import { ExplanationFeedback, ExplanationQueue } from '../src/ExplanationFeedback'
import '../src/learning.css'

createRoot(document.getElementById('root')!).render(<div className="lc"><main>
  <ExplanationFeedback id="enrollment" account="learner" csrf="fixture" refresh={async () => {}}/>
  <ExplanationQueue account="reviewer" csrf="fixture"/>
</main></div>)
