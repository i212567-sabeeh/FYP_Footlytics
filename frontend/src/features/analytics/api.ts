import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiRequest, isQueueOutage } from '../../api/client'
import { listRecords } from '../football/api'
import { jobsKey, mediaKey } from '../media/api'
import type { JobType, ProcessingJob } from '../media/types'
import type { BallResult, EventsResult, LinkablePlayer, LinkedPlayers, MatchEvent, MatchEventType, PlayerAnalytics, PlayerHeatmap, PlayerPath,
  TeamAnalytics, TeamAssignment, TeamSnapshot, TrackCoverageSummary, TrackHeatmap, TrackPath, TrajectoryResult } from './types'

export const analyticsKey = (matchId: number) => [...mediaKey(matchId), 'analytics'] as const
export const playerKey = (matchId: number) => [...analyticsKey(matchId), 'players'] as const
export const tacticsKey = (matchId: number) => [...analyticsKey(matchId), 'tactics'] as const
export const assignmentsKey = (matchId: number) => [...analyticsKey(matchId), 'assignments'] as const
export const trajectoryKey = (matchId: number) => [...analyticsKey(matchId), 'trajectories'] as const
export const ballKey = (matchId: number) => [...analyticsKey(matchId), 'ball'] as const
export const eventsKey = (matchId: number) => [...analyticsKey(matchId), 'events'] as const
// Linked-player totals depend on the track analytics and on staff links.
export const linkedKey = (matchId: number) => [...analyticsKey(matchId), 'linked'] as const
export const EVENT_PAGE = 25
export const SERIES_LIMIT = 100

/** Starts or retries one kind of match job; the job list refreshes either way. */
export function useJobAction<T extends JobType>(matchId: number) {
  const client = useQueryClient()
  const action = useMutation({
    mutationFn: ({ type, retryId }: { type: T; retryId?: number }) => apiRequest<ProcessingJob>(retryId !== undefined
      ? `jobs/${retryId}/retry` : `matches/${matchId}/jobs/${type.replaceAll('_', '-')}`, { method: 'POST' }),
    onSettled: () => client.invalidateQueries({ queryKey: jobsKey(matchId) }),
  })
  const error = isQueueOutage(action.error)
    ? 'The processing queue is unavailable. Restore the queue and retry the failed job.' : action.error?.message
  return { action, error }
}

export function jobVersion(jobs: ProcessingJob[], kinds: readonly JobType[]): string {
  return jobs.filter((job) => kinds.includes(job.job_type))
    .map((job) => `${job.id}:${job.status}:${job.retry_count}`).join('|')
}

// One result version never changes, so window focus, remounts and tab switches
// must not refetch (and briefly hide) it. Refresh and invalidation still reload it.
export function usePlayerAnalytics(matchId: number, version: string, offset: number) {
  return useQuery({ queryKey: [...playerKey(matchId), version, 'list', offset], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => listRecords<PlayerAnalytics>(`matches/${matchId}/player-analytics`, { offset, limit: 25 }, signal) })
}
export function useTrackCoverage(matchId: number, version: string) {
  return useQuery({ queryKey: [...playerKey(matchId), version, 'coverage'], staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<TrackCoverageSummary>(`matches/${matchId}/player-analytics/summary`, { signal }) })
}
export function usePlayerDetail(matchId: number, version: string, trackId: number | null) {
  return useQuery({ queryKey: [...playerKey(matchId), version, 'detail', trackId], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, enabled: trackId !== null,
    queryFn: ({ signal }) => apiRequest<PlayerAnalytics>(`matches/${matchId}/player-analytics/${trackId}`, { signal }) })
}
export function useHeatmap(matchId: number, version: string, trackId: number | null) {
  return useQuery({ queryKey: [...playerKey(matchId), version, 'heatmap', trackId], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, enabled: trackId !== null,
    queryFn: ({ signal }) => apiRequest<TrackHeatmap>(`matches/${matchId}/player-analytics/${trackId}/heatmap`, { signal }) })
}
export function useTrackPath(matchId: number, version: string, trackId: number | null) {
  return useQuery({ queryKey: [...playerKey(matchId), version, 'path', trackId], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, enabled: trackId !== null,
    queryFn: ({ signal }) => apiRequest<TrackPath>(`matches/${matchId}/player-analytics/${trackId}/path`, { signal }) })
}
export function useLinkablePlayers(matchId: number, enabled: boolean) {
  return useQuery({ queryKey: [...linkedKey(matchId), 'linkable'], enabled, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<LinkablePlayer[]>(`matches/${matchId}/linkable-players`, { signal }) })
}
export function useLinkedPlayers(matchId: number, version: string) {
  return useQuery({ queryKey: [...linkedKey(matchId), version, 'list'], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<LinkedPlayers>(`matches/${matchId}/linked-players`, { signal }) })
}
export function usePlayerHeatmap(matchId: number, version: string, playerId: number | null) {
  return useQuery({ queryKey: [...linkedKey(matchId), version, 'heatmap', playerId], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, enabled: playerId !== null,
    queryFn: ({ signal }) => apiRequest<PlayerHeatmap>(`matches/${matchId}/linked-players/${playerId}/heatmap`, { signal }) })
}
export function usePlayerPath(matchId: number, version: string, playerId: number | null) {
  return useQuery({ queryKey: [...linkedKey(matchId), version, 'path', playerId], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false, enabled: playerId !== null,
    queryFn: ({ signal }) => apiRequest<PlayerPath>(`matches/${matchId}/linked-players/${playerId}/path`, { signal }) })
}
export function useTeamAnalytics(matchId: number, version: string) {
  return useQuery({ queryKey: [...tacticsKey(matchId), version, 'summary'], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<TeamAnalytics>(`matches/${matchId}/team-analytics`, { signal }) })
}
export function useTrajectoryResult(matchId: number, version: string) {
  return useQuery({ queryKey: [...trajectoryKey(matchId), version], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<TrajectoryResult>(`matches/${matchId}/trajectories/summary`, { signal }) })
}
export function useAssignments(matchId: number, version: string) {
  return useQuery({ queryKey: [...assignmentsKey(matchId), version], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    // Assignment metadata is per track, not per frame. Traverse bounded pages so
    // tracks beyond page one are never incorrectly labelled Unknown in the table.
    queryFn: async ({ signal }) => {
      const items: TeamAssignment[] = []
      let offset = 0
      while (true) {
        const page = await listRecords<TeamAssignment>(`matches/${matchId}/team-assignments`, { offset, limit: 100 }, signal)
        items.push(...page.items)
        offset += page.items.length
        if (offset >= page.total) return items
        if (!page.items.length) throw new ApiError(409, 'Team assignments changed while loading. Refresh analytics.')
      }
    } })
}
export function useTeamSeries(matchId: number, version: string, jobId: number, offset: number) {
  return useQuery({ queryKey: [...tacticsKey(matchId), version, 'series', { teams: ['team_a', 'team_b'], jobId, offset, limit: SERIES_LIMIT }], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => {
      const [a, b] = await Promise.all(['team_a', 'team_b'].map((team) =>
        listRecords<TeamSnapshot>(`matches/${matchId}/team-analytics/${team}/series`, { offset, limit: SERIES_LIMIT }, signal)))
      // Series pages have no job ID. Recheck the existing summary contract after
      // loading to avoid comparing pages from different publications.
      const current = await apiRequest<TeamAnalytics>(`matches/${matchId}/team-analytics`, { signal })
      if (!a || !b || current.job_id !== jobId || a.total !== b.total) {
        throw new ApiError(409, 'Team tactics changed. Refresh analytics to load the current result.')
      }
      return { a, b }
    } })
}

// Experimental ball and event results. Only the Ball & Events tab loads them.
export function useBallResult(matchId: number, version: string) {
  return useQuery({ queryKey: [...ballKey(matchId), version], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<BallResult>(`matches/${matchId}/ball`, { signal }) })
}
export function useMatchEvents(matchId: number, version: string) {
  return useQuery({ queryKey: [...eventsKey(matchId), version, 'summary'], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest<EventsResult>(`matches/${matchId}/events`, { signal }) })
}
export function useEventItems(matchId: number, version: string, jobId: number, eventType: MatchEventType | '', offset: number) {
  return useQuery({ queryKey: [...eventsKey(matchId), version, 'items', { jobId, eventType, offset }], gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => {
      const page = await listRecords<MatchEvent>(`matches/${matchId}/events/items`, { event_type: eventType, offset, limit: EVENT_PAGE }, signal)
      // Event pages have no job ID: recheck the summary so a page from a newer
      // publication is never listed under an older summary.
      const current = await apiRequest<EventsResult>(`matches/${matchId}/events`, { signal })
      if (current.job_id !== jobId) throw new ApiError(409, 'Match events changed. Refresh analytics to load the current result.')
      return page
    } })
}
