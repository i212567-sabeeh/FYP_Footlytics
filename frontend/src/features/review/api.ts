import { useQuery } from '@tanstack/react-query'
import { apiBlobRequest, apiRequest } from '../../api/client'
import { mediaKey } from '../media/api'
import type { ReviewBoxes, ReviewFrame, ReviewKind, ReviewSummary, TrackAppearances } from './types'

export const reviewKey = (matchId: number) => [...mediaKey(matchId), 'review'] as const

export function useReviewSummary(matchId: number, kind: ReviewKind, videoId: number | undefined, jobsVersion: string, enabled: boolean) {
  return useQuery({
    queryKey: [...reviewKey(matchId), kind, 'summary', videoId, jobsVersion],
    queryFn: ({ signal }) => apiRequest<ReviewSummary>(`matches/${matchId}/${kind}/summary`, { signal }),
    enabled: enabled && videoId !== undefined,
    retry: false,
    gcTime: 0,
    // A versioned summary never changes: focus must not reload it (Refresh review still does).
    staleTime: Infinity, refetchOnWindowFocus: false,
  })
}

function headerNumber(headers: Headers, name: string, integer = true): number {
  const raw = headers.get(name)
  const value = raw?.trim() ? Number(raw) : NaN
  if (!Number.isFinite(value) || value < 0 || (integer && !Number.isSafeInteger(value))) {
    throw new Error('The preview metadata is incomplete. Refresh the review.')
  }
  return value
}

const CHANGED = 'The source or results changed. Refresh the review before loading another frame.'

function versionParams(summary: ReviewSummary, frame: number | null) {
  const params = new URLSearchParams({ job_id: String(summary.job_id), job_updated_at: summary.job_updated_at })
  if (frame !== null) params.set('frame_number', String(frame))
  return params
}

/** The saved boxes of one processed frame; without a frame, of the first frame with observations. */
export async function loadReviewBoxes(matchId: number, kind: ReviewKind, summary: ReviewSummary, frame: number | null, signal?: AbortSignal): Promise<ReviewBoxes> {
  const data = await apiRequest<ReviewBoxes>(`matches/${matchId}/${kind}/boxes?${versionParams(summary, frame)}`, { signal })
  const number = data.frame_number
  if (data.video_id !== summary.video_id || data.job_id !== summary.job_id || Date.parse(data.job_updated_at) !== Date.parse(summary.job_updated_at)
    || data.frame_width !== summary.frame_width || data.frame_height !== summary.frame_height
    || !Number.isSafeInteger(number) || number < summary.first_frame || number > summary.last_frame || (number - summary.first_frame) % summary.frame_stride !== 0
    || (frame !== null && number !== frame)) throw new Error(CHANGED)
  return data
}

/** The undrawn frame and its saved boxes, for drawing in the browser. */
export async function loadOverlayFrame(matchId: number, kind: ReviewKind, summary: ReviewSummary, frame: number | null, signal?: AbortSignal): Promise<ReviewFrame> {
  // Without a frame number the boxes choose the default frame; the image must then be that exact frame.
  const [data, image] = frame === null
    ? await loadReviewBoxes(matchId, kind, summary, null, signal).then(async (boxes) =>
      [boxes, await loadReviewFrame(matchId, kind, summary, boxes.frame_number, signal, true)] as const)
    : await Promise.all([loadReviewBoxes(matchId, kind, summary, frame, signal), loadReviewFrame(matchId, kind, summary, frame, signal, true)])
  if (image.frameNumber !== data.frame_number) throw new Error(CHANGED)
  return { ...image, boxes: data.boxes }
}

export function useTrackAppearances(matchId: number, summary: ReviewSummary, trackId: number | null) {
  return useQuery({
    queryKey: [...reviewKey(matchId), 'tracking', 'track', summary.job_id, summary.job_updated_at, trackId],
    queryFn: ({ signal }) => apiRequest<TrackAppearances>(`matches/${matchId}/tracking/tracks/${trackId}?${versionParams(summary, null)}`, { signal }),
    enabled: trackId !== null, retry: false, gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
  })
}

/** The saved frame with boxes drawn by the server, or (raw) the undrawn frame. */
export async function loadReviewFrame(matchId: number, kind: ReviewKind, summary: ReviewSummary, frame: number | null, signal?: AbortSignal, raw = false): Promise<ReviewFrame> {
  const params = versionParams(summary, frame)
  const { blob, headers } = await apiBlobRequest(`matches/${matchId}/${kind}/${raw ? 'frame' : 'preview'}?${params}`, { accept: 'image/jpeg', signal })
  if (blob.type !== 'image/jpeg' || blob.size === 0) throw new Error('The preview did not return a readable JPEG.')
  const number = headerNumber(headers, 'X-Frame-Number')
  const width = headerNumber(headers, 'X-Frame-Width'), height = headerNumber(headers, 'X-Frame-Height')
  if (headerNumber(headers, 'X-Video-Id') !== summary.video_id
    || headerNumber(headers, 'X-Job-Id') !== summary.job_id
    || Date.parse(headers.get('X-Job-Updated-At') ?? '') !== Date.parse(summary.job_updated_at)
    || width !== summary.frame_width || height !== summary.frame_height
    || number < summary.first_frame || number > summary.last_frame || (number - summary.first_frame) % summary.frame_stride !== 0
    || (frame !== null && number !== frame)) {
    throw new Error(CHANGED)
  }
  return { blob, frameNumber: number, timestamp: headerNumber(headers, 'X-Frame-Timestamp-Seconds', false), width, height }
}
