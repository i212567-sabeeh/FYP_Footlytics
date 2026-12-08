import { useCallback, useState } from 'react'
import { useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { ArrowLeft, Crosshair, Link2, Lock, RefreshCw, Route, ScanSearch, Video, VideoOff } from 'lucide-react'
import { Link, useParams } from 'react-router'
import { jobVersion } from '../features/analytics/api'
import { Note } from '../features/analytics/ResultState'
import { useCalibration } from '../features/calibration/api'
import { useRecord } from '../features/football/api'
import { useCapabilities } from '../features/football/hooks'
import type { FootballMatch } from '../features/football/types'
import { QueryState } from '../features/football/ui'
import { mediaKey, UPLOAD_PENDING, useMatchJobs, useMatchVideo, useVideoUploading } from '../features/media/api'
import { isActiveJob, type MatchVideo } from '../features/media/types'
import { useReviewSummary } from '../features/review/api'
import type { FrameSync } from '../features/review/FramePreview'
import { ReviewPanel } from '../features/review/ReviewPanel'
import type { ReviewKind, ReviewSummary } from '../features/review/types'

type CalibrationState = 'checking' | 'current' | 'outdated' | 'missing' | 'error'
const CALIBRATION: Record<CalibrationState, [string, string]> = {
  checking: ['Checking calibration…', 'border-line-strong text-slate-300'],
  current: ['Calibration current', 'border-emerald-400/30 bg-emerald-400/10 text-emerald-200'],
  outdated: ['Calibration out of date', 'border-amber-400/30 bg-amber-400/10 text-amber-200'],
  missing: ['No pitch calibration', 'border-amber-400/30 bg-amber-400/10 text-amber-200'],
  error: ['Calibration status unavailable', 'border-line-strong text-slate-300'],
}
// The jobs that publish the reviewed results; other stages never change them.
const REVIEW_JOBS = ['player_detection', 'player_tracking'] as const
const seconds = (value: number) => value < 60 ? `${value.toFixed(1)} s` : `${Math.floor(value / 60)}:${String(Math.round(value % 60)).padStart(2, '0')}`
// Tracking keeps the sampling of its detection result, so current results normally match.
const sameFrames = (a: ReviewSummary, b: ReviewSummary) => a.video_id === b.video_id
  && a.first_frame === b.first_frame && a.last_frame === b.last_frame && a.frame_stride === b.frame_stride

/** Lets both viewers show the same processed frame; off by default. */
function LinkViewers({ linked, compatible, onToggle }: { linked: boolean; compatible: boolean; onToggle: () => void }) {
  return <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-line bg-surface px-4 py-3 text-sm">
    <button type="button" className="button-secondary" aria-pressed={linked} disabled={!compatible} onClick={onToggle}>
      <Link2 aria-hidden="true" className="size-4" />Step both viewers together</button>
    <p className="min-w-0 flex-1 text-slate-400">{!compatible ? 'These results sample different frames, so their viewers cannot step together.'
      : linked ? 'Choosing a frame in either viewer shows the same frame in the other.' : 'Compare detection and tracking on the same frame as you step through the match.'}</p>
  </div>
}

function ReviewHeader({ match, video, calibration, onRefresh }: {
  match: FootballMatch; video: UseQueryResult<MatchVideo | null>; calibration: CalibrationState | null; onRefresh: () => void
}) {
  const chip = 'inline-flex max-w-full items-center gap-1.5 rounded-full border border-line-strong px-2.5 py-1'
  const source = video.data
  return <header className="relative overflow-hidden rounded-2xl border border-line bg-surface p-6 shadow-card sm:p-7">
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgb(60_203_127/0.12),transparent_60%)]" />
    <div className="relative flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
      <div className="min-w-0">
        <p className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.16em] text-emerald-300"><ScanSearch aria-hidden="true" className="size-4" />Detection &amp; tracking review</p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-balance text-slate-50 sm:text-3xl">{match.title}</h1>
        <p className="mt-2 text-sm text-slate-300">{match.team_a.name} <span className="text-slate-500">vs</span> {match.team_b.name}</p>
        <ul className="mt-4 flex flex-wrap gap-2 text-xs font-medium text-slate-300">
          <li className="rounded-full border border-emerald-400/30 bg-emerald-400/10 px-2.5 py-1 text-emerald-200">{match.match_format}</li>
          <li className={chip} title={source?.original_filename}>{source ? <Video aria-hidden="true" className="size-3.5 shrink-0 text-emerald-300" /> : <VideoOff aria-hidden="true" className="size-3.5 shrink-0 text-slate-500" />}
            <span className="truncate">{video.error ? 'Video status unavailable' : video.data === undefined ? 'Checking video…' : source ? source.original_filename : 'No source video yet'}</span></li>
          {source && <li className={`${chip} tabular-nums`}>{`${source.width} × ${source.height} · ${Number.isInteger(source.fps) ? source.fps : source.fps.toFixed(2)} fps · ${seconds(source.duration_seconds)}`}</li>}
          {calibration && <li className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${CALIBRATION[calibration][1]}`}>
            <Crosshair aria-hidden="true" className="size-3.5 shrink-0" />{CALIBRATION[calibration][0]}</li>}
        </ul>
      </div>
      <div className="flex shrink-0 flex-wrap gap-2 lg:justify-end">
        <Link className="button-secondary" to={`/matches/${match.id}`}><ArrowLeft aria-hidden="true" className="size-4" />Match details</Link>
        {source && <Link className="button-secondary" to={`/matches/${match.id}/calibration`}><Crosshair aria-hidden="true" className="size-4" />Pitch calibration</Link>}
        <button type="button" className="button-secondary" onClick={onRefresh}><RefreshCw aria-hidden="true" className="size-4" />Refresh review</button>
      </div>
    </div>
    <div className="relative mt-6 grid gap-3 border-t border-line pt-5 text-sm leading-6 text-slate-400 md:grid-cols-2">
      <p className="flex gap-3"><ScanSearch aria-hidden="true" className="mt-1 size-4 shrink-0 text-emerald-300" />
        <span><span className="font-medium text-slate-200">Detection (YOLO)</span> finds people in each processed frame and scores every box.</span></p>
      <p className="flex gap-3"><Route aria-hidden="true" className="mt-1 size-4 shrink-0 text-emerald-300" />
        <span><span className="font-medium text-slate-200">Tracking (ByteTrack)</span> links those detections across processed frames into temporary track IDs.</span></p>
    </div>
  </header>
}

function ReviewContent({ match }: { match: FootballMatch }) {
  const client = useQueryClient()
  const capability = useCapabilities()
  const video = useMatchVideo(match.id)
  const calibration = useCalibration(match.id, video.data?.id)
  const jobs = useMatchJobs(match.id, 0, true)
  const active = jobs.data?.items.some(isActiveJob) ?? false
  // Completion/retry changes of review jobs refresh current summaries; progress
  // updates and unrelated jobs do not reload a saved image or reset the chosen frame.
  const version = jobVersion(jobs.data?.items ?? [], REVIEW_JOBS)
  const detection = useReviewSummary(match.id, 'detections', video.data?.id, version, jobs.isSuccess && !video.error)
  const tracking = useReviewSummary(match.id, 'tracking', video.data?.id, version, jobs.isSuccess && !video.error)
  const canManage = capability.match && match.club.is_active && !match.is_archived
  const calibrated = !!calibration.data && calibration.data.video_id === video.data?.id
    && calibration.data.pitch_length_metres === match.pitch_length_metres
    && calibration.data.pitch_width_metres === match.pitch_width_metres && !calibration.error
  const calibrationState: CalibrationState | null = !video.data ? null : calibration.error ? 'error'
    : calibration.data === undefined ? 'checking' : !calibration.data ? 'missing' : calibrated ? 'current' : 'outdated'
  const uploading = useVideoUploading(match.id)
  const ready = calibrated && jobs.isSuccess && !jobs.error && !!video.data && !video.error && !active && !uploading
  // Loaded data stays usable through a failed background refresh, which is reported above.
  const loaded = jobs.data !== undefined && (video.data !== undefined || !video.error)
  const prerequisite = uploading ? UPLOAD_PENDING : !video.data ? 'Upload a match video first.' : !calibrated ? 'Save a current pitch calibration before starting processing.' : active ? 'A processing job is queued or running.' : null
  // Linked viewers share one chosen frame; each choice gets a new version so a
  // viewer can tell it from a re-render. The last shown frames seed a new link.
  const [linked, setLinked] = useState(false)
  const [shared, setShared] = useState<{ frame: number | null; version: number }>({ frame: null, version: 0 })
  const [lastShown, setLastShown] = useState<Partial<Record<ReviewKind, number>>>({})
  const detectionShown = useCallback((frame: number) => setLastShown((last) => last.detections === frame ? last : { ...last, detections: frame }), [])
  const trackingShown = useCallback((frame: number) => setLastShown((last) => last.tracking === frame ? last : { ...last, tracking: frame }), [])
  const both = detection.data && tracking.data && !detection.error && !tracking.error && detection.data.video_id === video.data?.id
    ? { detection: detection.data, tracking: tracking.data } : null
  const compatible = !!both && sameFrames(both.detection, both.tracking)
  const sync: FrameSync | undefined = linked && compatible
    ? { ...shared, onFrame: (frame) => setShared((current) => ({ frame, version: current.version + 1 })) } : undefined
  function toggleLink() {
    if (!linked) {
      const frame = lastShown.tracking ?? lastShown.detections ?? null
      setShared((current) => ({ frame, version: current.version + 1 }))
    }
    setLinked(!linked)
  }

  return <>
    <ReviewHeader match={match} video={video} calibration={calibrationState} onRefresh={() => void client.invalidateQueries({ queryKey: mediaKey(match.id) })} />
    <QueryState query={video} />
    <QueryState query={jobs} />
    {video.data && <QueryState query={calibration} />}
    {!canManage && <Note icon={Lock}>Read-only review.</Note>}
    {loaded && both && <LinkViewers linked={!!sync} compatible={compatible} onToggle={toggleLink} />}
    {loaded && <div className="mt-6 grid min-w-0 gap-6 2xl:grid-cols-2">
      <ReviewPanel matchId={match.id} videoId={video.data?.id} kind="detections" query={detection}
        latest={jobs.data?.items.find((job) => job.video_id === video.data?.id && job.job_type === 'player_detection')}
        canManage={canManage} canRun={ready} prerequisite={prerequisite} sync={sync} onShown={detectionShown} />
      <ReviewPanel matchId={match.id} videoId={video.data?.id} kind="tracking" query={tracking}
        latest={jobs.data?.items.find((job) => job.video_id === video.data?.id && job.job_type === 'player_tracking')}
        canManage={canManage} canRun={ready && detection.isSuccess && !detection.error}
        prerequisite={prerequisite ?? (!detection.isSuccess || detection.error ? 'Current detection results are required before tracking.' : null)}
        sync={sync} onShown={trackingShown} />
    </div>}
  </>
}

export function ReviewPage() {
  const { matchId } = useParams()
  const match = useRecord<FootballMatch>(`matches/${matchId}`)
  return <section className="min-w-0">
    <QueryState query={match} />
    {match.data && <ReviewContent key={match.data.id} match={match.data} />}
  </section>
}
