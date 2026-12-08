import type { TrackTeam } from '../analytics/types'
import type { JobStatus } from '../media/types'

export type ReviewKind = 'detections' | 'tracking'

interface ReviewBase {
  job_id: number
  job_updated_at: string
  status: JobStatus
  video_id: number
  processed_frames: number
  frame_stride: number
  first_frame: number
  last_frame: number
  frame_width: number
  frame_height: number
}

export interface DetectionReviewSummary extends ReviewBase {
  total_detections: number
  average_detections_per_processed_frame: number
}

export interface TrackingReviewSummary extends ReviewBase {
  unique_tracks: number
  tracked_rows: number
  average_visible_tracks_per_frame: number
}

export type ReviewSummary = DetectionReviewSummary | TrackingReviewSummary

export interface ReviewFrame {
  blob: Blob
  frameNumber: number
  timestamp: number
  width: number
  height: number
  /** The saved boxes, when the browser draws them over the undrawn frame. */
  boxes?: ReviewBox[]
}

/** One saved observation in frame pixels; team and name only for staff-labelled tracks. */
export interface ReviewBox {
  x1: number
  y1: number
  x2: number
  y2: number
  confidence: number
  track_id: number | null
  team: TrackTeam | null
  player_name: string | null
}

export interface ReviewBoxes {
  job_id: number
  job_updated_at: string
  video_id: number
  frame_number: number
  frame_width: number
  frame_height: number
  boxes: ReviewBox[]
}

/** Where one track appears: runs of consecutive processed frames, first and last frame of each. */
export interface TrackAppearances {
  job_id: number
  job_updated_at: string
  track_id: number
  observations: number
  first_frame: number
  last_frame: number
  segments: [number, number][]
  team: TrackTeam | null
  player_name: string | null
}
