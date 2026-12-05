import { Component } from 'react'

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false, error: null }
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error }
  }

  componentDidCatch(error, info) {
    // Preserve full error visibility in console for diagnostics
    console.error('ErrorBoundary caught render error:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="flex min-h-screen items-center justify-center bg-[#101317] px-6 text-[#F1EEE8]">
          <div className="max-w-md rounded-2xl border border-[#A33B42]/40 bg-[#171C21] p-8 text-center shadow-2xl">
            <p className="text-xs font-mono uppercase tracking-widest text-[#C4AD88]">
              Sanctuary Recovery
            </p>
            <h1 className="mt-2 font-cinematic text-2xl font-semibold text-[#F1EEE8]">
              Unable to render this view
            </h1>
            <p className="mt-2 text-xs text-[#858A8D]">
              {this.state.error?.message || 'An unexpected rendering error occurred.'}
            </p>
            <div className="mt-6 flex justify-center gap-3">
              <button
                type="button"
                onClick={() => this.setState({ hasError: false, error: null })}
                className="rounded-lg bg-[#A33B42] px-5 py-2 text-xs font-semibold text-white hover:bg-[#702B34] transition"
              >
                Retry
              </button>
              <a
                href="/dashboard"
                className="rounded-lg border border-white/10 px-5 py-2 text-xs text-[#858A8D] hover:text-white transition"
              >
                Return to Archive
              </a>
            </div>
          </div>
        </main>
      )
    }

    return this.props.children
  }
}
