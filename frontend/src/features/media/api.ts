import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiRequest } from '../../api/client'
import { listRecords } from '../football/api'
import { isActiveJob, type MatchVideo, type ProcessingJob, type SystemStatus } from './types'

export const mediaKey = (matchId: number) => ['football', 'media', matchId] as const
export const videoKey = (matchId: number) => [...mediaKey(matchId), 'video'] as const
export const jobsKey = (matchId: number) => [...mediaKey(matchId), 'jobs'] as const
export const uploadKey = (matchId: number) => [...mediaKey(matchId), 'upload'] as const
export const UPLOAD_PENDING = 'Wait for the video upload to finish.'

/** True while a video upload or replacement for this match is in flight, on any
 * page: the request continues after its form unmounts, and a job started
 * meanwhile would run on the video being replaced. */
export function useVideoUploading(matchId: number) {
  return useIsMutating({ mutationKey: uploadKey(matchId) }) > 0
}

/** Network and server failures can be brief, so an active job keeps polling
 * through them; a rejected request (4xx) needs user attention instead. */
export function canKeepPolling(error: Error | null) {
  return !(error instanceof ApiError && error.status >= 400 && error.status < 500)
}

export function useMatchVideo(matchId: number) {
  return useQuery({
    queryKey: videoKey(matchId),
    queryFn: ({ signal }) => apiRequest<MatchVideo | null>(`matches/${matchId}/video`, { signal }),
  })
}

export function useMatchJobs(matchId: number, offset: number, enabled: boolean) {
  return useQuery({
    queryKey: [...jobsKey(matchId), offset],
    enabled,
    queryFn: ({ signal }) => listRecords<ProcessingJob>(`matches/${matchId}/jobs`, { offset, limit: 25 }, signal),
    // Terminal pages need no timer.
    refetchInterval: (query) => canKeepPolling(query.state.error) && query.state.data?.items.some(isActiveJob) ? 2000 : false,
  })
}

export function usePreparation(matchId: number, videoId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: [...jobsKey(matchId), 'preparation', videoId],
    enabled,
    queryFn: ({ signal }) => apiRequest<ProcessingJob | null>(`matches/${matchId}/jobs/video-preparation`, { signal }),
    refetchInterval: (query) => canKeepPolling(query.state.error) && query.state.data && isActiveJob(query.state.data) ? 2000 : false,
  })
}

/** Cancels a queued job or marks a stale running job abandoned; the backend
 * decides whether that is allowed and keeps an audit record. */
export function useCancelJob(matchId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ jobId, reason }: { jobId: number; reason?: string }) =>
      apiRequest<ProcessingJob>(`jobs/${jobId}/cancel`, { method: 'POST', body: reason ? { reason } : {} }),
    onSettled: () => client.invalidateQueries({ queryKey: mediaKey(matchId) }),
  })
}

export const systemStatusKey = ['system', 'status'] as const

/** API readiness: database, Redis and worker availability (no connection details). */
export function useSystemStatus(enabled = true) {
  return useQuery({
    queryKey: systemStatusKey,
    enabled,
    queryFn: ({ signal }) => apiRequest<SystemStatus>('health/ready', { signal }),
    refetchInterval: 30000,
    // 503 still carries a body, but any failure means status is unknown here.
    retry: false,
  })
}

export function uploadVideo(matchId: number, file: File, replace: boolean) {
  const body = new FormData()
  body.append('file', file)
  return apiRequest<MatchVideo>(`matches/${matchId}/video`, { method: replace ? 'PUT' : 'POST', body })
}
