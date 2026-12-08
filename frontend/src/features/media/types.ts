export interface MatchVideo {
  id: number
  match_id: number
  original_filename: string
  file_size_bytes: number
  mime_type: string
  container_format: string | null
  codec: string | null
  width: number
  height: number
  fps: number
  duration_seconds: number
  frame_count: number | null
  uploaded_by_user_id: number
  sha256: string | null
  warning_message: string | null
  created_at: string
  updated_at: string
}

export type JobStatus = 'queued' | 'running' | 'completed' | 'completed_with_warnings' | 'failed' | 'cancelled'
export type JobType = 'video_preparation' | 'player_detection' | 'player_tracking'
  | 'team_classification' | 'coordinate_mapping' | 'trajectory_cleaning'
  | 'player_analytics' | 'team_tactical_analytics' | 'match_report'
  | 'ball_tracking' | 'match_events' | 'video_export'

export const JOB_LABELS: Record<JobType, string> = {
  video_preparation: 'Video preparation', player_detection: 'Player detection', player_tracking: 'Player tracking',
  team_classification: 'Team classification', coordinate_mapping: 'Pitch coordinate mapping',
  trajectory_cleaning: 'Trajectory cleaning', player_analytics: 'Track analytics',
  team_tactical_analytics: 'Team tactical analytics',
  match_report: 'Match PDF report',
  ball_tracking: 'Ball tracking (experimental)', match_events: 'Match events (experimental)',
  video_export: 'Annotated video export',
}
export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  queued: 'Queued', running: 'Running', completed: 'Completed',
  completed_with_warnings: 'Completed with warnings', failed: 'Failed', cancelled: 'Cancelled',
}

/** Backend assessment of an active job; stable between polls (elapsed time is
 * derived here from `waiting_since`). */
export interface JobHealth {
  state: 'ok' | 'delayed' | 'stale'
  reason: 'no_worker' | 'worker_busy' | 'not_claimed' | 'queue_unreachable' | 'no_progress' | null
  /** Queued: when it was (re)queued. Running: its last progress report. */
  waiting_since: string
  stale_after_seconds: number
  can_cancel: boolean
  recovery_action: 'cancel' | 'abandon' | null
}

export interface ProcessingJob {
  id: number
  match_id: number
  video_id: number
  job_type: JobType
  status: JobStatus
  progress_percent: number
  current_stage: string | null
  created_by_user_id: number
  started_at: string | null
  finished_at: string | null
  error_message: string | null
  warning_message: string | null
  retry_count: number
  created_at: string
  updated_at: string
  /** Present for queued or running jobs (absent from older API responses). */
  health?: JobHealth | null
}

export interface SystemStatus {
  status: 'ready' | 'degraded' | 'unavailable'
  api: 'ok'
  database: 'ok' | 'unavailable'
  redis: 'ok' | 'unavailable'
  worker: { status: 'available' | 'busy' | 'unavailable' | 'unknown'; count: number; busy: number; last_heartbeat_seconds_ago: number | null }
}

export function isActiveJob(job: Pick<ProcessingJob, 'status'>): boolean {
  return job.status === 'queued' || job.status === 'running'
}
