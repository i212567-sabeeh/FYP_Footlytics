import { Component, type ReactNode } from 'react'
import { CircleAlert, RotateCw } from 'lucide-react'
import { MessagePanel } from './MessagePanel'

interface ErrorBoundaryProps {
  children: ReactNode
  /** A change (for example the route path) clears a caught error. */
  resetKey?: unknown
  /** Replaces the full document reload; used by tests. */
  onReload?: () => void
}

interface ErrorBoundaryState { failed: boolean; codeMissing: boolean; resetKey: unknown }

// The code of a lazily loaded page could not be fetched (a dropped connection,
// or a redeploy that replaced the file). React keeps a failed import, so only a
// full reload can load that page again. Chrome/Edge, Firefox, Safari, Vite CSS.
const CODE_LOAD_FAILURE = /dynamically imported module|Importing a module script failed|Unable to preload CSS/i

/** Contains a page that fails to render, including a lazily loaded page whose
 * chunk cannot be downloaded, so the app shell and navigation stay usable. */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { failed: false, codeMissing: false, resetKey: this.props.resetKey }

  static getDerivedStateFromError(error: unknown): Partial<ErrorBoundaryState> {
    return { failed: true, codeMissing: error instanceof Error && CODE_LOAD_FAILURE.test(error.message) }
  }

  static getDerivedStateFromProps(props: ErrorBoundaryProps, state: ErrorBoundaryState): Partial<ErrorBoundaryState> | null {
    return Object.is(props.resetKey, state.resetKey) ? null : { failed: false, codeMissing: false, resetKey: props.resetKey }
  }

  render() {
    if (!this.state.failed) return this.props.children
    const reload = this.props.onReload ?? (() => window.location.reload())
    if (this.state.codeMissing) return <MessagePanel icon={CircleAlert} tone="danger" title="Something went wrong" actions={
      <button className="button-primary" onClick={reload}><RotateCw aria-hidden="true" className="size-4" />Reload page</button>
    }>
      <p role="alert">This page could not be loaded. Reload the page to try again, or choose another page.</p>
    </MessagePanel>
    return <MessagePanel icon={CircleAlert} tone="danger" title="Something went wrong" actions={<>
      <button className="button-primary" onClick={() => this.setState({ failed: false })}><RotateCw aria-hidden="true" className="size-4" />Try again</button>
      <button className="button-secondary" onClick={reload}>Reload page</button>
    </>}>
      <p role="alert">This page could not be displayed. Try again, reload the page or choose another page.</p>
    </MessagePanel>
  }
}
