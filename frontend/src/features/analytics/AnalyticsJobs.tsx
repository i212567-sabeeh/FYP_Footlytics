import { Activity, ArrowRight, Lock, Network, Play, RotateCw, TriangleAlert, Workflow, type LucideIcon } from 'lucide-react'
import { Link } from 'react-router'
import { StatusBadge } from '../../components/StatusBadge'
import { UPLOAD_PENDING, useVideoUploading } from '../media/api'
import { JobHealthNotice } from '../media/JobHealthNotice'
import { isActiveJob, JOB_LABELS, JOB_STATUS_LABELS, type JobType, type ProcessingJob } from '../media/types'
import { useJobAction } from './api'
import type { Availability } from './results'
import { AvailabilityBadge, Note } from './ResultState'

type AnalyticsJob = 'player_analytics' | 'team_tactical_analytics'
const JOBS: readonly [AnalyticsJob, LucideIcon][] = [['player_analytics', Activity], ['team_tactical_analytics', Network]]

/** Progress of active jobs that have no card in this section. */
export function OtherActiveJobs({ jobs, own, matchId, canManage }: { jobs: ProcessingJob[]; own: readonly JobType[]; matchId: number; canManage: boolean }) {
  return <>{jobs.filter((job) => isActiveJob(job) && !own.includes(job.job_type)).map((job) => <div key={job.id} className="mt-4">
    <p className="text-sm text-sky-200" role="status">
      {JOB_LABELS[job.job_type]} is {JOB_STATUS_LABELS[job.status].toLowerCase()} · {job.current_stage?.replaceAll('_', ' ')} · {job.progress_percent}%</p>
    <JobHealthNotice job={job} matchId={matchId} canManage={canManage} /></div>)}</>
}

/** One job kind: its latest attempt, the current output state and start/retry actions. */
export function JobCard({ type, icon: Icon, latest, matchId, canManage, disabled, pending, output, startLabel, onStart, onRetry }: {
  type: JobType; icon: LucideIcon; latest: ProcessingJob | undefined; matchId: number; canManage: boolean; disabled: boolean; pending: boolean
  output: Availability; startLabel: string; onStart: () => void; onRetry: (jobId: number) => void
}) {
  return <article className="flex min-w-0 flex-col rounded-xl border border-line bg-canvas/40 p-5" aria-label={`${JOB_LABELS[type]} processing`}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="flex items-center gap-2 font-semibold"><Icon aria-hidden="true" className="size-4 text-emerald-300" />{JOB_LABELS[type]}</h3>
      {latest && <StatusBadge status={latest.status} />}
    </div>
    {latest ? <div className="mt-3 space-y-1.5 text-sm leading-6 text-slate-300">
      <p className="tabular-nums text-slate-400">Job #{latest.id} · {latest.progress_percent}% · Retries: {latest.retry_count}</p>
      <p>Stage: {latest.current_stage?.replaceAll('_', ' ') || 'Not started'}</p>
      {isActiveJob(latest) && <progress aria-label={`${JOB_LABELS[type]} progress`} className="progress-bar mt-1" max={100} value={latest.progress_percent} />}
      <JobHealthNotice job={latest} matchId={matchId} canManage={canManage} />
      {latest.error_message && <p className={`break-words ${latest.status === 'cancelled' ? 'text-slate-300' : 'text-red-300'}`}>{latest.error_message}</p>}
      {latest.warning_message && <p className="break-words text-amber-200">{latest.warning_message}</p>}
    </div> : <p className="mt-3 text-sm text-slate-400">No recent {JOB_LABELS[type].toLowerCase()} job.</p>}
    <p className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-4 text-xs text-slate-400">Current output <AvailabilityBadge state={output} /></p>
    {canManage && <div className="mt-4 flex flex-wrap gap-2">
      <button className="button-primary" disabled={disabled} onClick={onStart}><Play aria-hidden="true" className="size-4" />{pending ? 'Submitting…' : startLabel}</button>
      {latest && ['failed', 'cancelled'].includes(latest.status) && <button className="button-secondary" aria-label={`Retry ${JOB_LABELS[type]} job ${latest.id}`}
        disabled={disabled} onClick={() => onRetry(latest.id)}><RotateCw aria-hidden="true" className="size-4" />Retry</button>}
    </div>}
  </article>
}

export function AnalyticsJobs({ matchId, jobs, canManage, trajectoriesReady, assignmentsReady, outputs }: {
  matchId: number; jobs: ProcessingJob[]; canManage: boolean; trajectoriesReady: boolean; assignmentsReady: boolean
  outputs: Record<AnalyticsJob, Availability>
}) {
  const active = jobs.some(isActiveJob)
  const uploading = useVideoUploading(matchId)
  const { action, error } = useJobAction<AnalyticsJob>(matchId)
  return <section className="panel" aria-labelledby="analytics-processing-heading">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 id="analytics-processing-heading" className="flex items-center gap-2 text-xl font-semibold"><Workflow aria-hidden="true" className="size-5 text-emerald-300" />Analytics processing</h2>
        <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-400">Generation runs in the background. Visiting this page never starts a job. Published results remain available while a new attempt runs.</p>
      </div>
      <Link className="button-secondary" to={`/matches/${matchId}`}>All match processing<ArrowRight aria-hidden="true" className="size-4" /></Link>
    </div>
    {!trajectoriesReady && <Note icon={TriangleAlert} tone="amber">Current trajectory cleaning must be completed first. Complete the prerequisite processing before generating analytics.</Note>}
    {trajectoriesReady && !assignmentsReady && <Note icon={TriangleAlert} tone="amber">Current team assignments are required before team tactical analytics. Complete team classification first.</Note>}
    {!canManage && <Note icon={Lock}>Read-only analytics. Generating results requires an editable match and an Admin, Coach or Analyst role.</Note>}
    {canManage && uploading && <Note icon={TriangleAlert} tone="amber">{UPLOAD_PENDING}</Note>}
    {error && <p className="mt-3 break-words text-sm text-red-300" role="alert">{error}</p>}
    <OtherActiveJobs jobs={jobs} own={JOBS.map(([type]) => type)} matchId={matchId} canManage={canManage} />
    <div className="mt-5 grid gap-4 md:grid-cols-2">{JOBS.map(([type, Icon]) => <JobCard key={type} type={type} icon={Icon}
      latest={jobs.find((job) => job.job_type === type)} matchId={matchId} canManage={canManage} output={outputs[type]}
      disabled={action.isPending || active || uploading || !trajectoriesReady || (type === 'team_tactical_analytics' && !assignmentsReady)}
      pending={action.isPending && action.variables.type === type}
      startLabel={type === 'player_analytics' ? 'Generate Track Analytics' : 'Generate Team Tactical Analytics'}
      onStart={() => action.mutate({ type })} onRetry={(retryId) => action.mutate({ type, retryId })} />)}</div>
  </section>
}
