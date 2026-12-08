import { apiBlobRequest } from '../../api/client'
import { mediaKey } from '../media/api'

export const reportKey = (matchId: number) => [...mediaKey(matchId), 'report'] as const
export interface ReportStatus {
  available: boolean
  current: boolean
  stale: boolean
  job_id: number | null
  summary: {
    generated_at: string
    page_count: number
    size_bytes: number
    player_rows: number
    team_rows: number
    heatmaps: number
    sections: string[]
  } | null
}
export type DownloadKind = 'report' | 'player-analytics' | 'team-analytics'

export const videoExportKey = (matchId: number) => [...reportKey(matchId), 'video-export'] as const
export interface VideoExportSummary {
  generated_at: string
  frame_count: number
  width: number
  height: number
  fps: number
  duration_seconds: number
  codec: 'h264' | 'mpeg4'
  size_bytes: number
  tracking_job_id: number
  tracks_drawn: number
  labelled_tracks: number
  named_tracks: number
  held_frames: number
  ball_trail: boolean
  ball_job_id: number | null
  ball_frames: number
}
export interface VideoExportStatus {
  available: boolean
  current: boolean
  stale: boolean
  job_id: number | null
  summary: VideoExportSummary | null
  ball_available: boolean
}

async function saveDownload(path: string, type: string, filename: string) {
  const { blob, headers } = await apiBlobRequest(path, { accept: type })
  if (!headers.get('Content-Type')?.toLowerCase().startsWith(type) || blob.size === 0) {
    throw new Error('The download was empty or in an unexpected format. Refresh and try again.')
  }
  // Filenames are generated locally, never derived from untrusted response paths.
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  try { link.click() } finally {
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

export function downloadReportFile(matchId: number, kind: DownloadKind) {
  const pdf = kind === 'report'
  return saveDownload(`matches/${matchId}/${pdf ? 'report/file' : `exports/${kind}.csv`}`, pdf ? 'application/pdf' : 'text/csv',
    `footlytics-match-${matchId}-${kind}.${pdf ? 'pdf' : 'csv'}`)
}

export function downloadVideoExport(matchId: number) {
  return saveDownload(`matches/${matchId}/video-export/file`, 'video/mp4', `footlytics-match-${matchId}-annotated.mp4`)
}
