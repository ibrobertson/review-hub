import { Component, StrictMode, type ErrorInfo, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import App from './App'
import { startMobileTableLabels } from './mobileTables'

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Review Hub UI error:', error, info)
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 32, maxWidth: 640, margin: '48px auto', background: '#1e2023', border: '1px solid #5c3534', borderRadius: 8 }}>
          <h2 style={{ marginBottom: 8, color: '#f19690' }}>Something went wrong rendering this view</h2>
          <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: '#d6dbe0', background: '#141517', padding: 12, borderRadius: 6, overflow: 'auto' }}>
            {this.state.error.message}
          </pre>
          <div style={{ display: 'flex', gap: 8, marginTop: 14 }}>
            <button className="btn primary" onClick={() => window.location.assign('/')}>
              Return to Needs You
            </button>
            <button className="btn" onClick={() => window.location.reload()}>
              Reload
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
)

startMobileTableLabels()
