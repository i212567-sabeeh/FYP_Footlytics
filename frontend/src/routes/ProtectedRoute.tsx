import { LoaderCircle, LogOut, RotateCw, ShieldAlert } from 'lucide-react'
import { Navigate, Outlet, useLocation } from 'react-router'
import { MessagePanel } from '../components/MessagePanel'
import { useAuth } from '../hooks/useAuth'

export function ProtectedRoute() {
  const auth = useAuth()
  const location = useLocation()
  if (!auth.accessToken) {
    // Keep filters such as ?club_id= so sign-in returns to the same view.
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  }
  if (auth.isLoading) return <p role="status" className="flex items-center gap-2 py-8 text-sm text-slate-400">
    <LoaderCircle aria-hidden="true" className="size-4 animate-spin text-emerald-400 motion-reduce:animate-none" />Checking your session…</p>
  // Only a failed first check blocks the page. A failed later re-check keeps the
  // verified user's page (and any unsaved input) mounted and reports it inline.
  if (auth.error && auth.user) {
    return <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2.5 text-sm text-amber-100">
        <p role="alert" className="flex min-w-0 items-start gap-2"><ShieldAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          Your session could not be re-checked. {auth.error.message}</p>
        <button className="button-secondary" onClick={auth.retrySession}><RotateCw aria-hidden="true" className="size-4" />Try again</button>
      </div>
      <Outlet />
    </>
  }
  if (auth.error) {
    return <MessagePanel icon={ShieldAlert} tone="danger" title="Unable to verify your session" actions={<>
      <button className="button-primary" onClick={auth.retrySession}><RotateCw aria-hidden="true" className="size-4" />Try again</button>
      <button className="button-secondary" onClick={auth.logout}><LogOut aria-hidden="true" className="size-4" />Sign out</button>
    </>}>
      <p role="alert">{auth.error.message}</p>
    </MessagePanel>
  }
  return auth.user ? <Outlet /> : <Navigate to="/login" replace />
}
