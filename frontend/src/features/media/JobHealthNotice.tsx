import { useEffect, useState } from 'react'
import { CircleSlash, ServerOff, TriangleAlert } from 'lucide-react'
import { useCancelJob, useSystemStatus } from './api'
import { jobHealthMessage } from './jobHealth'
import { isActiveJob, type ProcessingJob } from './types'

/** Re-renders periodically so elapsed waiting time stays current. */
function useNow(intervalMs = 30000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs)
    return () => window.clearInterval(timer)
  }, [intervalMs])
  return now
}

/** Warning and recovery action for an active job. The action appears only when
 * the backend marks it permitted and the user can manage the match. */
export function JobHealthNotice({ job, matchId, canManage }: { job: ProcessingJob; matchId: number; canManage: boolean }) {
  const now = useNow()
  const cancel = useCancelJob(matchId)
  const [confirming, setConfirming] = useState(false)
  const [reason, setReason] = useState('')
  if (!isActiveJob(job)) return null
  const message = jobHealthMessage(job, now)
  const health = job.health
  const action = canManage && health?.can_cancel ? health.recovery_action : null
  const label = action === 'abandon' ? 'Mark job abandoned' : 'Cancel queued job'
  if (!message && !action) return null
  return <div className="mt-3 min-w-0 space-y-2 text-sm">
    {message && <p role="status" className={`flex items-start gap-2 break-words ${health?.state === 'stale' ? 'text-amber-200' : 'text-slate-300'}`}>
      <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />{message}</p>}
    {action && !confirming && <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs" onClick={() => setConfirming(true)}>
      <CircleSlash aria-hidden="true" className="size-3.5" />{label}</button>}
    {action && confirming && <form className="space-y-2 rounded-lg border border-line bg-canvas/40 p-3" onSubmit={(event) => {
      event.preventDefault()
      cancel.mutate({ jobId: job.id, reason: reason.trim() || undefined }, { onSuccess: () => setConfirming(false) })
    }}>
      <p className="text-xs text-slate-300">{action === 'abandon'
        ? 'The job is marked cancelled; any partial output stays unpublished. You can retry it afterwards.'
        : 'The job is removed from the queue before it starts. You can retry it afterwards.'}</p>
      <label className="block text-xs text-slate-400">Reason (optional)
        <input className="field-input mt-1 w-full py-1.5 text-sm" maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="button-primary min-h-8 px-3 py-1 text-xs" disabled={cancel.isPending}>{cancel.isPending ? 'Cancelling…' : `Confirm: ${label.toLowerCase()}`}</button>
        <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs" disabled={cancel.isPending} onClick={() => setConfirming(false)}>Keep job</button>
      </div>
    </form>}
    {cancel.error && <p role="alert" className="break-words text-red-300">{cancel.error.message}</p>}
  </div>
}

/** Banner for processing pages when no worker or no queue is available. */
export function WorkerStatusNotice() {
  const status = useSystemStatus()
  const data = status.data
  if (!data) return null
  const text = data.redis !== 'ok'
    ? 'The processing queue cannot be reached. New jobs cannot be queued and queued jobs will not start until it is restored.'
    : data.worker.status === 'unavailable'
      ? 'No processing worker is currently available. Queued jobs wait until a worker starts.'
      : null
  if (!text) return null
  return <p role="status" className="mt-4 flex items-start gap-2 rounded-xl border border-amber-400/30 bg-amber-400/5 p-3 text-sm text-amber-100">
    <ServerOff aria-hidden="true" className="mt-0.5 size-4 shrink-0" />{text}</p>
}
