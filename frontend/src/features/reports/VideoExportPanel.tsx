import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clapperboard, Download, LoaderCircle, Lock, Play, RotateCw } from 'lucide-react'
import { StatusBadge } from '../../components/StatusBadge'
import { apiRequest } from '../../api/client'
import { jobVersion } from '../analytics/api'
import type { Availability } from '../analytics/results'
import { AvailabilityBadge, Note } from '../analytics/ResultState'
import { jobsKey, UPLOAD_PENDING, useVideoUploading } from '../media/api'
import { JobHealthNotice } from '../media/JobHealthNotice'
import { isActiveJob, type ProcessingJob } from '../media/types'
import { downloadVideoExport, videoExportKey, type VideoExportStatus, type VideoExportSummary } from './api'

const CODECS: Record<VideoExportSummary['codec'], string> = { h264: 'H.264', mpeg4: 'MPEG-4 Part 2' }

function fileSize(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`
}
function duration(seconds: number): string {
  const whole = Math.round(seconds)
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

/** An MP4 of the source video with the saved tracking boxes drawn on it. */
export function VideoExportPanel({ matchId, version, jobs, canManage }: {
  matchId: number; version: string; jobs: ProcessingJob[]; canManage: boolean
}) {
  const client = useQueryClient()
  const [ballTrail, setBallTrail] = useState(false)
  // Versioned like the results it draws: focus must not refetch and hide it.
  const query = useQuery({ queryKey: [...videoExportKey(matchId), version, jobVersion(jobs, ['video_export'])], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<VideoExportStatus>(`matches/${matchId}/video-export`, { signal }) })
  const latest = jobs.find((job) => job.job_type === 'video_export')
  const uploading = useVideoUploading(matchId)
  const active = jobs.some(isActiveJob)
  const status = query.isSuccess && !query.isFetching ? query.data : undefined
  const trail = ballTrail && !!status?.ball_available
  const generate = useMutation({ mutationFn: (retryId?: number) => apiRequest<ProcessingJob>(retryId === undefined
    ? `matches/${matchId}/jobs/video-export${trail ? '?ball_trail=true' : ''}` : `jobs/${retryId}/retry`, { method: 'POST' }),
    onSettled: () => Promise.all([client.invalidateQueries({ queryKey: jobsKey(matchId) }), client.invalidateQueries({ queryKey: videoExportKey(matchId) })]),
  })
  const download = useMutation({ mutationFn: () => downloadVideoExport(matchId),
    onError: () => client.invalidateQueries({ queryKey: videoExportKey(matchId) }),
  })
  const state: Availability = query.error ? 'error' : !status ? 'checking' : status.current ? 'available' : status.stale ? 'stale' : 'missing'
  const summary = status?.current ? status.summary : null
  const blocked = active || uploading || generate.isPending
  return <section className="panel" aria-labelledby="video-export-heading">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 id="video-export-heading" className="flex items-center gap-2 text-xl font-semibold"><Clapperboard aria-hidden="true" className="size-5 text-emerald-300" />Annotated video</h2>
      <AvailabilityBadge state={state} />
    </div>
    <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-400">Download the match video with the saved tracking boxes drawn on every frame: Team A sky blue, Team B amber, other tracks slate, with linked player names. Nothing is detected again; frames between processed frames repeat the last processed boxes.</p>
    {!canManage && <Note icon={Lock}>Read-only. Generating an annotated video requires an editable Match and an Admin, Coach or Analyst role.</Note>}
    <div className="mt-4 space-y-2 text-sm">
      {query.isPending || query.isFetching ? <p className="text-slate-400" role="status">Checking annotated video…</p> : null}
      {query.error && <p className="text-red-300" role="alert">Could not load the annotated video status. {query.error.message}</p>}
      {status && !status.available && !status.stale && <p className="text-slate-300">No annotated video generated yet.</p>}
      {status?.stale && <p className="text-amber-200">{status.available
        ? 'The tracking result, team labels or player links have changed. Regenerate the annotated video to download it.'
        : 'The saved annotated video is missing or damaged. Regenerate it.'}</p>}
      {summary && <p className="text-emerald-300">{`Current annotated video · ${duration(summary.duration_seconds)} · Generated ${new Date(summary.generated_at).toLocaleString()}`}</p>}
      {canManage && uploading && <p className="text-slate-400">{UPLOAD_PENDING}</p>}
    </div>
    {summary && <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
      {[['Resolution', `${summary.width} × ${summary.height}`], ['Codec', CODECS[summary.codec]], ['File size', fileSize(summary.size_bytes)],
        ['Tracks drawn', summary.tracks_drawn], ['Named tracks', summary.named_tracks], ['Ball trail', summary.ball_trail ? 'Experimental' : 'Off']].map(([label, value]) =>
        <div key={label} className="rounded-lg border border-line bg-surface/60 px-3 py-2"><dt className="text-xs text-slate-400">{label}</dt><dd className="mt-0.5 font-semibold tabular-nums text-slate-100">{value}</dd></div>)}
    </dl>}
    {summary?.codec === 'mpeg4' && <p className="mt-3 text-xs leading-5 text-amber-200">MPEG-4 Part 2 does not play in most browsers. Open it in a desktop player such as VLC, or install ffmpeg with libx264 on the worker and regenerate for H.264.</p>}
    {latest && <div className="mt-4 rounded-lg border border-line bg-surface/60 p-3 text-sm" role="group" aria-label="Annotated video job">
      <div className="flex flex-wrap items-center justify-between gap-2"><span className="text-slate-300">{`Latest export · Job #${latest.id}`}</span><StatusBadge status={latest.status} /></div>
      <p className="mt-2 tabular-nums text-slate-400">{`${latest.current_stage?.replaceAll('_', ' ') || 'Queued'} · ${latest.progress_percent}%`}</p>
      {isActiveJob(latest) && <progress className="progress-bar mt-2" aria-label="Annotated video progress" value={latest.progress_percent} max={100} />}
      <JobHealthNotice job={latest} matchId={matchId} canManage={canManage} />
      {latest.error_message && <p className={`mt-2 break-words ${latest.status === 'cancelled' ? 'text-slate-300' : 'text-red-300'}`}>{latest.error_message}</p>}
      {latest.warning_message && <p className="mt-2 break-words text-amber-200">{latest.warning_message}</p>}
    </div>}
    {canManage && <div className="mt-4">
      <label className="flex items-start gap-2 text-sm text-slate-300">
        <input type="checkbox" className="mt-1" checked={trail} disabled={!status?.ball_available || blocked} onChange={(event) => setBallTrail(event.target.checked)} />
        <span>Draw the experimental ball trail
          <span className="block text-xs text-slate-500">{status?.ball_available
            ? 'Adds the current ball track: a filled ball where it was detected, a ring where it was estimated between detections. Ball tracking is experimental and can miss or confuse the ball.'
            : 'Needs a current ball track. Run ball tracking on the Ball & Events tab first.'}</span></span>
      </label>
    </div>}
    <div className="mt-4 flex flex-wrap gap-2">
      {canManage && <button className="button-primary" disabled={blocked} onClick={() => generate.mutate(undefined)}>
        <Play aria-hidden="true" className="size-4" />{generate.isPending && generate.variables === undefined ? 'Submitting…' : 'Generate annotated video'}</button>}
      {canManage && latest && ['failed', 'cancelled'].includes(latest.status) && <button className="button-secondary" disabled={blocked} onClick={() => generate.mutate(latest.id)}>
        <RotateCw aria-hidden="true" className="size-4" />Retry annotated video</button>}
      <button className="button-secondary" disabled={!summary || download.isPending} onClick={() => download.mutate()}>
        {download.isPending ? <LoaderCircle aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" /> : <Download aria-hidden="true" className="size-4" />}Download annotated video</button>
    </div>
    {download.isPending && <p className="mt-4 text-sm text-slate-300" role="status">Preparing download…</p>}
    {(generate.error || download.error) && <p className="mt-4 break-words text-sm text-red-300" role="alert">{generate.error?.message || download.error?.message}</p>}
  </section>
}
