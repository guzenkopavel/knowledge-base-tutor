import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { AuthGate } from './AuthGate';
import './style.css';

const passwordMode=document.querySelector<HTMLMetaElement>('meta[name="voice-auth-mode"]')?.content==='password';
createRoot(document.getElementById('root')!).render(<React.StrictMode>{passwordMode?<AuthGate />:<App />}</React.StrictMode>);
