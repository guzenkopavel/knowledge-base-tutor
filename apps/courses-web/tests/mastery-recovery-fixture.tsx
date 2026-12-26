import { createRoot } from 'react-dom/client'
import MasterySession from '../src/MasterySession'
import '../src/style.css'

const teachers = new URLSearchParams(location.search).has('teachers')
  ? [{ id: 'first', name: 'Первый' }, { id: 'second', name: 'Второй' }] : []
createRoot(document.getElementById('root')!).render(<MasterySession id="fixture" title="Проверка встречи"
  csrf="fixture" account="fixture" teachers={teachers} changesSupported={false} home={() => {}} openRecords={() => {}}/>)
