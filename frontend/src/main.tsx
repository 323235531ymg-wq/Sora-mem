import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import AuthGate from './AuthGate.tsx'
import { installGlobalDiagnostics } from './DiagnosticErrorBoundary.tsx'

installGlobalDiagnostics()

// Chrome 扩展 side panel 嵌入 iframe 时会带 #ext=chrome，主前端读到后挂类给 CSS 用
if (typeof window !== 'undefined' && window.location.hash.includes('ext=chrome')) {
  document.documentElement.classList.add('sora-embed-ext')
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate>
      <App />
    </AuthGate>
  </StrictMode>,
)
