import { StatusBadge } from '../../components/StatusBadge'
import { isActiveJob, JOB_LABELS, type ProcessingJob } from './types'

/** A match's latest job: its status, what it is and, while active, its progress. */
export function LatestJobState({ job }: { job: Pick<ProcessingJob, 'job_type' | 'status' | 'progress_percent'> | null }) {
  if (!job) return <span className="text-xs text-slate-400">No processing yet</span>
  return <span className="flex flex-col items-start gap-1 sm:items-end">
    <StatusBadge status={job.status} />
    <span className="text-xs text-slate-400">{JOB_LABELS[job.job_type]}{isActiveJob(job) ? ` · ${job.progress_percent}%` : ''}</span>
  </span>
}
