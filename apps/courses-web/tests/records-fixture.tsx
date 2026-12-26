import React from 'react'
import { createRoot } from 'react-dom/client'
import LearningRecords from '../src/LearningRecords'

createRoot(document.getElementById('root')!).render(
  <LearningRecords csrf="fixture" run={fn => { void fn() }}/>
)
