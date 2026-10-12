import { isActiveJob, type JobHealth, type ProcessingJob } from './types'

const REASONS: Record<NonNullable<JobHealth['reason']>, string> = {
  no_worker: 'No active worker appears to be processing this job.',
  worker_busy: 'A worker is busy with other processing; this job starts when it is free.',
  not_claimed: 'An idle worker has not claimed it, so its queue entry may have been lost. Cancel it and retry.',
  queue_unreachable: 'The processing queue cannot be reached.',
  no_progress: 'The worker may have stopped. Mark the job abandoned, then retry it.',
}

export function minutesSince(iso: string, now: number): number {
  const elapsed = now - Date.parse(iso)
  return Number.isFinite(elapsed) ? Math.max(0, Math.floor(elapsed / 60000)) : 0
}

const minutes = (count: number) => `${count} minute${count === 1 ? '' : 's'}`

/** One sentence for a delayed or stale job, e.g. "Queued for 18 minutes. No active
 * worker appears to be processing this job." Null while the job looks healthy. */
export function jobHealthMessage(job: ProcessingJob, now: number): string | null {
  const health = job.health
  if (!health || health.state === 'ok' || !isActiveJob(job)) return null
  const waited = minutes(minutesSince(health.waiting_since, now))
  const lead = job.status === 'queued' ? `Queued for ${waited}.` : `No progress reported for ${waited}.`
  return health.reason ? `${lead} ${REASONS[health.reason]}` : lead
}
