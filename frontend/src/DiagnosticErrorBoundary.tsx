import { reportClientDiagnostic } from './api'


function reasonText(reason: unknown): { message: string; stack?: string } {
  if (reason instanceof Error) return { message: reason.message, stack: reason.stack }
  try { return { message: typeof reason === 'string' ? reason : JSON.stringify(reason) } }
  catch { return { message: String(reason) } }
}


let globalDiagnosticsInstalled = false

export function installGlobalDiagnostics() {
  if (globalDiagnosticsInstalled || typeof window === 'undefined') return
  globalDiagnosticsInstalled = true

  window.addEventListener('error', (event) => {
    const detail = reasonText(event.error || event.message)
    void reportClientDiagnostic({
      event: 'window_error',
      message: detail.message,
      stack: detail.stack,
      meta: { filename: event.filename, lineno: event.lineno, colno: event.colno },
    })
  })

  window.addEventListener('unhandledrejection', (event) => {
    const detail = reasonText(event.reason)
    void reportClientDiagnostic({
      event: 'unhandled_rejection',
      message: detail.message,
      stack: detail.stack,
    })
  })

  window.addEventListener('sora-native-diagnostic', (event) => {
    const detail = event instanceof CustomEvent ? event.detail : ''
    void reportClientDiagnostic({
      event: 'native_webview_diagnostic',
      message: String(detail || ''),
    })
  })
}

