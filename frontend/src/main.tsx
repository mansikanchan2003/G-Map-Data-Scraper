import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { installPrefetch } from './lib/prefetch'

// Pages open at once: their code and data fetched ahead (lib/prefetch.ts).
installPrefetch()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
