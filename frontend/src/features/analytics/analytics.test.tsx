import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { focusManager, QueryClient, QueryClientProvider, type UseQueryResult } from '@tanstack/react-query'
import { MemoryRouter, useNavigate } from 'react-router'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { AppProviders } from '../../components/AppProviders'
import { setAccessToken } from '../auth/tokenStorage'
import type { Role } from '../auth/types'
import type { ProcessingJob } from '../media/types'
import * as fixture from './__fixtures__/analytics'
import { peakBasis, speedBasis, sprintText } from './format'
import { HeatmapView } from './HeatmapPanel'
import { PathView } from './MovementPath'
import { centroidSegments, seriesPoints } from './series'
import { TeamTacticsPanel } from './TeamTacticsPanel'
import type { TeamAnalytics, TeamAssignment, TrackTeam } from './types'

const fetchMock = vi.fn<typeof fetch>()
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const page = <T,>(items: T[], url: URL, defaultLimit = 25) => {
  const offset = Number(url.searchParams.get('offset') ?? 0), limit = Number(url.searchParams.get('limit') ?? defaultLimit)
  return { items: items.slice(offset, offset + limit), total: items.length, offset, limit }
}
let state: {
  role: Role; matchStatus: number; missingPlayers: boolean; missingTactics: boolean; missingTrajectories: boolean
  assignments: TeamAssignment[]; jobs: ProcessingJob[]; stale: boolean; missingBall: boolean
}
async function defaultApi(input: RequestInfo | URL, options?: RequestInit): Promise<Response> {
  const url = new URL(String(input), 'http://localhost'), path = url.pathname
  if (path === '/api/auth/me') return json({ ...fixture.user, roles: [state.role] })
  if (path === '/api/matches/1') return state.matchStatus === 200 ? json(fixture.match) : json({ detail: 'Match is not accessible.' }, state.matchStatus)
  if (path === '/api/matches/1/video') return json(fixture.video)
  if (path === '/api/matches/1/jobs/video-preparation') return json(null)
  if (path === '/api/matches/1/jobs') return json(page(state.jobs, url))
  if (path === '/api/matches/1/report') return json({ available: false, current: false, stale: false, job_id: null, summary: null })
  if (path === '/api/matches/1/video-export') return json({ available: false, current: false, stale: false, job_id: null, summary: null, ball_available: false })
  if (path === '/api/matches/1/calibration') return json(null)
  if (path === '/api/matches/1/player-analytics') return state.missingPlayers
    ? json({ detail: 'Generate player analytics first.' }, 409) : json(page(fixture.players, url))
  if (path === '/api/matches/1/player-analytics/summary') return state.missingPlayers
    ? json({ detail: 'Generate player analytics first.' }, 409) : json(fixture.coverage)
  if (path === '/api/matches/1/linkable-players') return json(fixture.linkable)
  if (path === '/api/matches/1/linked-players') return json(fixture.linkedPlayers)
  if (/\/linked-players\/\d+\/heatmap$/.test(path)) return json(fixture.playerHeatmap)
  if (/\/linked-players\/\d+\/path$/.test(path)) return json({ ...fixture.path, player_id: 21, player_name: 'Ava North', track_ids: [3, 17] })
  if (options?.method === 'PATCH' && /\/tracks\/\d+\/player$/.test(path)) {
    const trackId = Number(path.split('/').at(-2))
    const { player_id: playerId } = JSON.parse(String(options.body)) as { player_id: number | null }
    const name = fixture.linkable.find((player) => player.player_id === playerId)?.player_name ?? null
    state.assignments = state.assignments.map((row) => row.track_id === trackId
      ? { ...row, player_id: playerId, player_name: name, updated_by_user_id: 1, updated_at: '2026-10-04T13:05:00Z' } : row)
    return json(state.assignments.find((row) => row.track_id === trackId))
  }
  if (/\/player-analytics\/\d+$/.test(path)) {    const result = fixture.players.find((row) => row.track_id === Number(path.split('/').at(-1)))
    return result ? json(result) : json({ detail: 'Track not found.' }, 404)
  }
  if (path.endsWith('/path')) return json(fixture.path)
  if (path.endsWith('/heatmap')) return path.includes('/3/') ? json(fixture.heatmap)
    : json({ ...fixture.heatmap, track_id: 17, total_occupancy_seconds: 0, observed_coverage_percent: 0, coverage_warning: 'No usable observed intervals.', cells: [] })
  if (path === '/api/matches/1/trajectories/summary') return state.missingTrajectories
    ? json({ detail: 'Current cleaned trajectories are required.' }, 409) : json(fixture.trajectories)
  if (path === '/api/matches/1/team-assignments') return json(page(state.assignments, url, 100))
  if (path === '/api/matches/1/team-analytics') return state.stale
    ? json({ detail: 'Team analytics are stale after team assignments changed.' }, 409)
    : state.missingTactics ? json({ detail: 'Generate team tactical analytics first.' }, 409) : json(fixture.tactics)
  if (path.endsWith('/series')) return json(page(path.includes('team_a') ? fixture.seriesA : fixture.seriesB, url, 100))
  if (path === '/api/matches/1/ball') return state.missingBall
    ? json({ detail: 'No ball tracking results are available yet.' }, 409) : json(fixture.ball)
  if (path.startsWith('/api/matches/1/events')) {
    // Events need the current ball track and assignments, like the backend.
    if (state.missingBall) return json({ detail: 'No ball tracking results are available yet.' }, 409)
    if (state.stale) return json({ detail: 'Match events are stale. Infer them again from the current ball track, trajectories and team assignments.' }, 409)
    const type = url.searchParams.get('event_type')
    return path.endsWith('/items') ? json(page(fixture.eventItems.filter((event) => !type || event.event_type === type), url)) : json(fixture.events)
  }
  if (options?.method === 'PATCH' && /\/tracks\/\d+\/team$/.test(path)) {
    const trackId = Number(path.split('/').at(-2))
    const { team } = JSON.parse(String(options.body)) as { team: TrackTeam | null }
    state.assignments = state.assignments.map((row) => row.track_id === trackId
      ? { ...row, manual_team: team, effective_team: team ?? row.automatic_team, updated_by_user_id: 1, updated_at: '2026-10-04T13:00:00Z' } : row)
    state.stale = true
    return json(state.assignments.find((row) => row.track_id === trackId))
  }
  if (options?.method === 'POST' && path.includes('/jobs/')) {
    const kind = path.split('/').at(-1)?.replaceAll('-', '_')
    const job: ProcessingJob = { ...fixture.job, id: 13, job_type: (['team_tactical_analytics', 'ball_tracking', 'match_events'] as const).find((type) => type === kind) ?? 'player_analytics',
      status: 'queued', progress_percent: 0, current_stage: 'queued' }
    state.jobs = [job, ...state.jobs]
    return json(job, 202)
  }
  return json({ detail: 'Unexpected fixture request.' }, 404)
}
function Navigation() {
  const navigate = useNavigate()
  return <button onClick={() => void navigate('/matches/2/analytics')}>Test: another match</button>
}
function renderPage(path = '/matches/1/analytics', authenticated = true) {
  setAccessToken(authenticated ? 'analytics-test-token' : null)
  return render(<AppProviders><MemoryRouter initialEntries={[path]}><App /><Navigation /></MemoryRouter></AppProviders>)
}
async function openTab(name: string) { fireEvent.click(await screen.findByRole('tab', { name })) }
const panel = (name: string) => within(screen.getByRole('region', { name }))
const requests = (pattern: RegExp) => fetchMock.mock.calls.filter(([url]) => pattern.test(String(url)))
function expectMetric(region: ReturnType<typeof within>, label: string, value: string) {
  expect(region.getByText(label).nextElementSibling).toHaveTextContent(value)
}
// The dashboard is a lazy route chunk. Its first (cold) import took 1–2.7 s here,
// mostly under parallel load, which no test should spend inside a find timeout.
beforeAll(async () => { await import('../../pages/AnalyticsPage') })
beforeEach(() => {
  state = { role: 'coach', matchStatus: 200, missingPlayers: false, missingTactics: false, missingTrajectories: false,
    assignments: structuredClone(fixture.assignments), jobs: [fixture.job, { ...fixture.job, id: 12, job_type: 'team_tactical_analytics' }], stale: false, missingBall: false }
  setAccessToken(null)
  fetchMock.mockReset().mockImplementation(defaultApi)
  vi.stubGlobal('fetch', fetchMock)
  // The browser integration check uses real layout; jsdom has no layout observer.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return new DOMRect(0, 0, 640, this.classList.contains('recharts-legend-wrapper') ? 20 : 280)
  })
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); focusManager.setFocused(undefined) })
/** A return to the browser tab: TanStack Query refetches stale focus-enabled queries. */
const returnToTab = () => act(async () => { focusManager.setFocused(false); focusManager.setFocused(true) })

describe('analytics routing and authorization', () => {
  it('requires authentication without fetching any match analytics', async () => {
    renderPage(undefined, false)
    expect(await screen.findByRole('heading', { name: 'Sign in to FOOTLYTICS' })).toBeVisible()
    expect(requests(/\/matches\//)).toHaveLength(0)
  })
  it('opens the authorized dashboard from Match Details without starting jobs', async () => {
    renderPage('/matches/1')
    fireEvent.click(await screen.findByRole('link', { name: 'View Analytics' }))
    await vi.dynamicImportSettled()
    expect(await screen.findByRole('heading', { name: 'Analysis overview' })).toBeVisible()
    await waitFor(() => expectMetric(panel('Analysis overview'), 'Analyzed tracks', '2'))
    expectMetric(panel('Analysis overview'), 'Pitch dimensions', '40 × 20 m')
    expect(fetchMock.mock.calls.filter(([, options]) => options?.method === 'POST')).toHaveLength(0)
  })
  it.each([403, 404])('handles denied/cross-club match status %s without fetching analytics', async (status) => {
    state.matchStatus = status
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('Match is not accessible.')
    expect(requests(/\/(player-analytics|team-analytics|team-assignments)/)).toHaveLength(0)
  })
  it('rejects the Player role before requesting match data', async () => {
    state.role = 'player'; renderPage()
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeVisible()
    expect(requests(/\/matches\//)).toHaveLength(0)
  })
  it('does not show Players an analytics entry point', async () => {
    state.role = 'player'; renderPage('/matches/1')
    await screen.findByRole('heading', { name: fixture.match.title })
    expect(screen.queryByRole('link', { name: 'View Analytics' })).not.toBeInTheDocument()
  })
  it('supports keyboard tab navigation', async () => {
    renderPage()
    const overview = await screen.findByRole('tab', { name: 'Overview' })
    overview.focus(); fireEvent.keyDown(overview, { key: 'ArrowRight' })
    expect(screen.getByRole('tab', { name: 'Tracks' })).toHaveFocus()
    expect(screen.getByRole('tab', { name: 'Tracks' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Tracks' }), { key: 'End' })
    expect(screen.getByRole('tab', { name: 'Ball & Events' })).toHaveFocus()
  })
  it('clears analytics on session expiry', async () => {
    const clear = vi.spyOn(QueryClient.prototype, 'clear')
    fetchMock.mockImplementation((input, options) => String(input).includes('/player-analytics')
      ? Promise.resolve(json({ detail: 'Expired session.' }, 401)) : defaultApi(input, options))
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Sign in to FOOTLYTICS' })).toBeVisible()
    // The dashboard (headed by the match title) is gone and the cached results were discarded.
    expect(screen.queryByRole('heading', { name: fixture.match.title })).not.toBeInTheDocument()
    expect(clear).toHaveBeenCalled()
  })
})

describe('player metrics and selection', () => {
  it('renders API values, null speeds, effective teams and Unknown without invented identities', async () => {
    renderPage(); await openTab('Tracks')
    await screen.findByRole('button', { name: 'View Track 3' })
    const row3 = within(screen.getByRole('button', { name: 'View Track 3' }).closest('tr')!)
    expect(row3.getByText('123.5 m')).toBeVisible()
    expect(row3.getByText('1:05')).toBeVisible()
    expect(row3.getByText('6.8 km/h')).toBeVisible()
    // The table shows the sustained peak, never the raw single-window maximum.
    expect(row3.getByText('23.4 km/h')).toBeVisible()
    expect(row3.queryByText('27.0 km/h')).not.toBeInTheDocument()
    expect(row3.getByText('21.7% of video')).toBeVisible()
    expect(row3.getByText('30.5 m')).toBeVisible()
    expect(row3.getByText('Team A')).toBeVisible()
    expect(await screen.findByRole('note', { name: 'Track coverage' })).toHaveTextContent('not footballers')
    const row17 = within(screen.getByRole('button', { name: 'View Track 17' }).closest('tr')!)
    // No measured movement window: distance, both speeds, sprints and sprint distance.
    expect(row17.getAllByText('Unavailable')).toHaveLength(5)
    expect(row17.queryByText('0.0 m')).not.toBeInTheDocument()
    expect(row17.getByText('Unknown')).toBeVisible()
  })
  it('sorts the current page without changing backend metrics and leaves nulls last', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.change(await screen.findByLabelText('Sort current page'), { target: { value: 'total_distance_metres' } })
    const order = () => panel('Track metrics table').getAllByRole('button').map((button) => button.textContent)
    expect(order()).toEqual(['Track 17', 'Track 3'])
    fireEvent.click(screen.getByRole('button', { name: 'Reverse sort order' }))
    expect(order()).toEqual(['Track 3', 'Track 17'])
    fireEvent.change(screen.getByLabelText('Sort current page'), { target: { value: 'peak_speed_kmh' } })
    expect(order()).toEqual(['Track 3', 'Track 17'])
    expect(requests(/\/player-analytics\?/)).toHaveLength(1)
  })
  it('selects the correct track details and does not retain the preceding track during loading', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    await screen.findByRole('button', { name: 'View Track 3 heatmap' })
    const details = panel('Track 3 details')
    for (const [label, value] of [['Total distance', '123.5 m'], ['Observed duration', '1:05'], ['Average speed', '6.8 km/h'],
      ['Peak speed', '23.4 km/h'], ['Fastest single window (raw)', '27.0 km/h'], ['Sprint count', '2'], ['Sprint distance', '30.5 m'],
      ['Sprint duration', '4.2 s'], ['Longest continuous run', '40.0 s'], ['Segments', '2']]) {
      expectMetric(details, label!, value!)
    }
    expect(details.getAllByText('Usable observations')).toHaveLength(2)  // Coverage summary and quality group.
    expect(details.getByText('Fastest single movement window of at least 0.2 s. Raw: one jumpy foot point can inflate it.')).toBeVisible()
    expect(await details.findByText('Highest mean speed over at least 1 s of continuous measured movement.')).toBeVisible()
    let finish!: (response: Response) => void
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/player-analytics/17')
      ? new Promise((resolve) => { finish = resolve }) : defaultApi(input, options))
    fireEvent.click(screen.getByRole('button', { name: 'View Track 17' }))
    expect(await screen.findByText('Loading track details…')).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Track 3 details' })).not.toBeInTheDocument()
    expect(panel('Track 17 details').queryByText('123.5 m')).not.toBeInTheDocument()
    finish(json(fixture.players[1]))
    await screen.findByRole('button', { name: 'View Track 17 heatmap' })
    // Track 17 has no measured movement window: its API zeros are not measurements.
    for (const label of ['Total distance', 'Sprint count', 'Sprint distance', 'Sprint duration']) {
      expectMetric(panel('Track 17 details'), label, 'Unavailable')
    }
    expect(requests(/\/player-analytics\/17$/)).toHaveLength(1)
  })
  it('does not reuse a previous match or selected track on navigation', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    await screen.findByRole('button', { name: 'View Track 3 heatmap' })
    fetchMock.mockImplementation((input, options) => {
      const path = new URL(String(input), 'http://localhost').pathname
      if (path === '/api/matches/2') return Promise.resolve(json({ ...fixture.match, id: 2, title: 'Other match' }))
      if (path === '/api/matches/2/video') return Promise.resolve(json({ ...fixture.video, id: 22, match_id: 2 }))
      if (path === '/api/matches/2/jobs') return Promise.resolve(json({ items: [], total: 0, offset: 0, limit: 25 }))
      return defaultApi(input, options)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Test: another match' }))
    expect(await screen.findByText('Other match')).toBeVisible()
    await openTab('Tracks')
    expect(await screen.findByText('Track analytics have not been generated yet.')).toBeVisible()
    expect(screen.queryByText('123.5 m')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Track 3 details' })).not.toBeInTheDocument()
  })
  it('distinguishes unavailable assignment data from known Unknown labels', async () => {
    fetchMock.mockImplementation((input, options) => String(input).includes('/team-assignments')
      ? Promise.resolve(json({ detail: 'Assignments are stale.' }, 409)) : defaultApi(input, options))
    renderPage(); await openTab('Tracks')
    expect(await screen.findAllByText('Team unavailable')).toHaveLength(2)
    expect(panel('Track metrics table').queryByText('Unknown')).not.toBeInTheDocument()
  })
})

describe('observed occupancy heatmaps', () => {
  it('uses the backend pitch dimensions and cell bounds without swapping X and Y', () => {
    render(<HeatmapView data={fixture.heatmap} />)
    const pitch = screen.getByRole('img', { name: 'Track 3 occupancy heatmap, 40 by 20 metres' })
    expect(pitch).toHaveAttribute('viewBox', '0 0 40 20')
    const cells = pitch.querySelectorAll('rect[data-x-bin]')
    expect(cells).toHaveLength(2)
    expect(cells[0]).toHaveAttribute('x', '10'); expect(cells[0]).toHaveAttribute('y', '10')
    expect(cells[0]).toHaveAttribute('width', '10'); expect(cells[0]).toHaveAttribute('height', '5')
    expect(cells[1]).toHaveAttribute('x', '30'); expect(cells[1]).toHaveAttribute('y', '0')
    expect(cells[1]).toHaveAttribute('data-occupancy-fraction', '0.8')
    expect(cells[0]?.getAttribute('fill')).not.toEqual(cells[1]?.getAttribute('fill'))
    expect(screen.getByLabelText('Occupancy intensity legend')).toHaveTextContent('0–80.0%')
  })
  it('loads only the selected track heatmap and explicitly handles empty occupancy', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3 heatmap' }))
    expect(await screen.findByRole('img', { name: /Track 3 occupancy heatmap/ })).toBeVisible()
    fireEvent.change(screen.getByLabelText('Heatmap Track ID'), { target: { value: '17' } })
    fireEvent.click(screen.getByRole('button', { name: 'Load heatmap' }))
    expect(await screen.findByText('No observed heatmap occupancy is available for Track 17.')).toBeVisible()
    expect(screen.queryByRole('img', { name: /occupancy heatmap/ })).not.toBeInTheDocument()
    expect(requests(/\/player-analytics\/17\/heatmap$/)).toHaveLength(1)
  })
  it('does not request an invalid track ID', async () => {
    renderPage(); await openTab('Heatmap')
    fireEvent.change(screen.getByLabelText('Heatmap Track ID'), { target: { value: '-2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Load heatmap' }))
    expect(screen.getByRole('alert')).toHaveTextContent('positive whole Track ID')
    expect(requests(/\/heatmap$/)).toHaveLength(0)
  })
  it('reports an absent track without reusing another track heatmap', async () => {
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/player-analytics/999/heatmap')
      ? Promise.resolve(json({ detail: 'Track not found in current player analytics.' }, 404)) : defaultApi(input, options))
    renderPage(); await openTab('Heatmap')
    fireEvent.change(screen.getByLabelText('Heatmap Track ID'), { target: { value: '999' } })
    fireEvent.click(screen.getByRole('button', { name: 'Load heatmap' }))
    expect(await screen.findByText('Track not found in current player analytics.')).toBeVisible()
    expect(screen.queryByRole('img', { name: /occupancy heatmap/ })).not.toBeInTheDocument()
  })
})

describe('measured movement paths', () => {
  it('draws each measured interval in pitch metres and highlights sprint-speed windows', () => {
    render(<PathView data={fixture.path} subject="Track 3" />)
    const pitch = screen.getByRole('img', { name: 'Track 3 measured movement path, 40 by 20 metres' })
    expect(pitch).toHaveAttribute('viewBox', '0 0 40 20')
    const lines = pitch.querySelectorAll('line[data-sprint]')
    expect(lines).toHaveLength(3)
    expect(lines[1]).toHaveAttribute('x1', '6'); expect(lines[1]).toHaveAttribute('x2', '10')
    expect(lines[1]).toHaveAttribute('data-sprint', 'true'); expect(lines[0]).toHaveAttribute('data-sprint', 'false')
    expect(lines[2]).toHaveAttribute('y1', '15'); expect(lines[2]).toHaveAttribute('x2', '24')
    expect(lines[0]?.getAttribute('stroke')).not.toEqual(lines[1]?.getAttribute('stroke'))
    expect(pitch.querySelector('[data-marker="start"]')).toHaveAttribute('cx', '5')
    expect(pitch.querySelector('[data-marker="end"]')).toBeInTheDocument()
    const legend = screen.getByLabelText('Path legend')
    expect(legend).toHaveTextContent('At or above sprint speed (25.2 km/h)')
    expect(legend).toHaveTextContent('Start 0:12'); expect(legend).toHaveTextContent('End 0:17')
    expect(screen.getByText(/joined for display/)).toBeVisible()
  })
  it('says so when a track has no measured movement', () => {
    render(<PathView data={{ ...fixture.path, intervals: [], measured_interval_count: 0, total_distance_metres: 0, active_duration_seconds: 0 }} subject="Track 17" />)
    expect(screen.getByRole('status')).toHaveTextContent('No measured movement is available for Track 17.')
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })
  it('switches the selected track between its heatmap and its measured path', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Movement path' }))
    expect(await screen.findByRole('img', { name: /Track 3 measured movement path/ })).toBeVisible()
    expect(requests(/\/player-analytics\/3\/path$/)).toHaveLength(1)
    expect(requests(/\/player-analytics\/3\/heatmap$/)).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Movement path' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Occupancy heatmap' }))
    expect(await screen.findByRole('img', { name: /Track 3 occupancy heatmap/ })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Occupancy heatmap' })).toHaveAttribute('aria-pressed', 'true')
  })
})

describe('players linked to tracks', () => {
  it('links a track to a squad player and names it on the Tracks tab', async () => {
    renderPage(); await openTab('Team Assignments')
    const select = await screen.findByLabelText('Player for Track 3')
    await waitFor(() => expect(select).toBeEnabled())
    expect(within(select).getByRole('group', { name: 'Team A' })).toHaveTextContent('#9 Ava North')
    expect(within(select).getByRole('group', { name: 'Team B' })).toHaveTextContent('Bo South')
    fireEvent.change(select, { target: { value: '21' } })
    fireEvent.click(screen.getByRole('button', { name: 'Link Track 3 to the chosen player' }))
    expect(await screen.findByText('Linked Track 3 to Ava North.')).toBeVisible()
    const mutation = fetchMock.mock.calls.find(([url, options]) => options?.method === 'PATCH' && String(url).endsWith('/tracks/3/player'))!
    expect(JSON.parse(String(mutation[1]?.body))).toEqual({ player_id: 21 })
    expect(await screen.findByRole('button', { name: 'Unlink Track 3' })).toBeVisible()
    await openTab('Tracks')
    expect(await screen.findByText('Ava North')).toBeVisible()
  })
  it('shows links read-only to club management without loading the squad', async () => {
    state.role = 'club_management'
    state.assignments = state.assignments.map((row) => row.track_id === 3 ? { ...row, player_id: 21, player_name: 'Ava North' } : row)
    renderPage(); await openTab('Team Assignments')
    expect(await screen.findByText('Ava North')).toBeVisible()
    expect(screen.queryByLabelText('Player for Track 3')).not.toBeInTheDocument()
    expect(requests(/linkable-players/)).toHaveLength(0)
  })
  it('totals linked tracks per player and opens their combined heatmap and path', async () => {
    renderPage(); await openTab('Players')
    const table = await screen.findByRole('region', { name: 'Linked player totals table' })
    expect(within(table).getByRole('button', { name: 'View Ava North' })).toHaveTextContent('#9 Ava North')
    expect(table).toHaveTextContent('3, 17'); expect(table).toHaveTextContent('412.5 m')
    expect(table).toHaveTextContent('2 (1 of 2 tracks)')
    expect(table).toHaveTextContent('Measured at the same time: Tracks 3 and 17.')
    fireEvent.click(within(table).getByRole('button', { name: 'View Ava North' }))
    expect(await screen.findByRole('img', { name: 'Ava North occupancy heatmap, 40 by 20 metres' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Movement path' }))
    expect(await screen.findByRole('img', { name: /Ava North measured movement path/ })).toBeVisible()
    expect(requests(/\/linked-players\/21\/path$/)).toHaveLength(1)
  })
  it('explains how to link players when none are linked', async () => {
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/linked-players')
      ? Promise.resolve(json({ ...fixture.linkedPlayers, items: [] })) : defaultApi(input, options))
    renderPage(); await openTab('Players')
    expect(await screen.findByText(/No tracks are linked to players yet/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Link tracks' }))
    expect(await screen.findByRole('tab', { name: 'Team Assignments' })).toHaveAttribute('aria-selected', 'true')
  })
})

describe('descriptive team tactics', () => {  it('shows width along Y, depth along X and separate geometric metrics for both teams', async () => {
    renderPage(); await openTab('Team Tactics')
    await screen.findByRole('region', { name: 'Team A' })
    for (const [label, value] of [['Average width', '9.2 m'], ['Average depth', '16.8 m'], ['Average centroid (X, Y)', '14.25, 8.50 m'],
      ['Compactness radius', '6.4 m'], ['Average player spacing', '10.8 m'], ['Team footprint (convex hull)', '50.5 m²'], ['Bounding-box area', '154.6 m²']]) {
      expectMetric(panel('Team A'), label!, value!)
    }
    expectMetric(panel('Team B'), 'Average width', '5.6 m')
    expectMetric(panel('Team B'), 'Average depth', '11.2 m')
    expectMetric(panel('Team B'), 'Team footprint (convex hull)', 'Unavailable')
    expect(panel('Team A').getByText('Range along pitch width (Y).')).toBeVisible()
    expect(panel('Team A').getByText('Range along pitch length (X).')).toBeVisible()
  })
  it('maps observed frames without interpolation and keeps insufficient/null metrics as gaps', () => {
    expect(seriesPoints(fixture.seriesA, fixture.seriesB, 'width_metres')).toEqual([
      { frame: 0, seconds: 0, a: 9.2, b: 5.6 }, { frame: 30, seconds: 1, a: null, b: 5.6 },
      { frame: 60, seconds: 2, a: 12.8, b: 5.6 }, { frame: 90, seconds: 3, a: 10.6, b: 5.6 },
    ])
    expect(seriesPoints([{ ...fixture.snapshot, sufficient_players: false }], [], 'centroid_x')[0]?.a).toBeNull()
    expect(seriesPoints([{ ...fixture.snapshot, width_metres: null }], [], 'width_metres')[0]?.a).toBeNull()
  })
  it('renders bounded series with a real null gap and changes centroid axes using backend values', async () => {
    renderPage(); await openTab('Team Tactics')
    await screen.findByText('View chart values')
    const chart = screen.getByRole('region', { name: 'Width over time' })
    await waitFor(() => expect(chart.querySelectorAll('.recharts-line')).toHaveLength(2))
    // Team A has one isolated point and one two-point segment, separated by null.
    const curve = chart.querySelector('.recharts-line-curve')?.getAttribute('d')
    expect(curve?.match(/M/g)).toHaveLength(2)
    expect(requests(/\/series\?/)).toHaveLength(2)
    for (const [url] of requests(/\/series\?/)) {
      expect(String(url)).toContain('limit=100'); expect(String(url)).toContain('offset=0')
    }
    const values = screen.getByText('View chart values').closest('details')!
    fireEvent.click(screen.getByText('View chart values')); values.open = true
    expect(within(values).getByRole('row', { name: '30 1.00 s Unavailable 5.60 m' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Tactical series metric'), { target: { value: 'centroid_x' } })
    expect(screen.getByRole('region', { name: 'Centroid X (length axis) over time' })).toBeInTheDocument()
    expect(within(values).getByRole('row', { name: '0 0.00 s 14.25 m 25.50 m' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Tactical series metric'), { target: { value: 'centroid_y' } })
    expect(within(values).getByRole('row', { name: '0 0.00 s 8.50 m 12.25 m' })).toBeInTheDocument()
    expect(requests(/\/series\?/)).toHaveLength(2)
  })
  it('rejects series when a different tactical publication appears during loading', async () => {
    let summaries = 0
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/team-analytics')
      ? Promise.resolve(json({ ...fixture.tactics, job_id: ++summaries === 1 ? 12 : 99 })) : defaultApi(input, options))
    renderPage(); await openTab('Team Tactics')
    expect(await screen.findByText('Team tactics changed. Refresh analytics to load the current result.')).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Width over time' })).not.toBeInTheDocument()
  })
  it('handles empty series without fake chart points', async () => {
    fetchMock.mockImplementation((input, options) => String(input).includes('/series?')
      ? Promise.resolve(json({ items: [], total: 0, offset: 0, limit: 100 })) : defaultApi(input, options))
    renderPage(); await openTab('Team Tactics')
    expect(await screen.findByText('No observed snapshots are available in this result.')).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Width over time' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next window' })).toBeDisabled()
  })
  it('keeps the tactics result on screen while the same version refetches', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const refetching = { data: fixture.tactics, error: null, status: 'success', isSuccess: true, isPending: false, isFetching: true } as unknown as UseQueryResult<TeamAnalytics>
    render(<QueryClientProvider client={client}><TeamTacticsPanel matchId={1} version="fixture" query={refetching} assignmentsChanged={false} /></QueryClientProvider>)
    expect(await screen.findByText('View chart values')).toBeInTheDocument()
    client.clear()
  })
})

describe('manual team assignment review', () => {
  it.each([['team_a', 'Team A'], ['team_b', 'Team B'], ['unknown', 'Unknown']] as const)('saves an explicit %s override for the selected track', async (team, label) => {
    renderPage(); await openTab('Team Assignments')
    fireEvent.change(await screen.findByLabelText('Override Track 17'), { target: { value: team } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Track 17 override' }))
    expect(await screen.findByText(`Saved Track 17 assignment. Effective team: ${label}.`)).toBeVisible()
    expect(screen.getByText(`Manual: ${label}`)).toBeVisible()
    const mutation = fetchMock.mock.calls.find(([, options]) => options?.method === 'PATCH')!
    expect(String(mutation[0])).toMatch(/\/tracks\/17\/team$/)
    expect(JSON.parse(String(mutation[1]?.body))).toEqual({ team })
  })
  it.each(['admin', 'coach', 'analyst'] as const)('lets %s intentionally edit a track', async (role) => {
    state.role = role; renderPage(); await openTab('Team Assignments')
    expect(await screen.findByLabelText('Override Track 3')).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Save Track 3 override' })).toBeDisabled()
    expect(fetchMock.mock.calls.filter(([, options]) => options?.method === 'PATCH')).toHaveLength(0)
  })
  it('gives Club Management read-only assignments and processing', async () => {
    state.role = 'club_management'; renderPage()
    expect(await screen.findByText(/Read-only analytics/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Generate Track Analytics' })).not.toBeInTheDocument()
    await openTab('Team Assignments')
    expect(await screen.findByText('Read-only assignment review.')).toBeVisible()
    expect(screen.queryByLabelText('Override Track 3')).not.toBeInTheDocument()
    expect(panel('Team assignment table').getByText('90.0%')).toBeVisible()
  })
  it('refreshes effective labels, clears overrides and invalidates tactics without refetching physical analytics', async () => {
    renderPage(); await openTab('Tracks')
    await screen.findByRole('button', { name: 'View Track 3' })
    const physicalRequests = requests(/\/player-analytics/).length
    const tacticalRequests = requests(/\/team-analytics$/).length
    await openTab('Team Assignments')
    fireEvent.change(await screen.findByLabelText('Override Track 3'), { target: { value: 'team_b' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Track 3 override' }))
    expect(await screen.findByText('Saved Track 3 assignment. Effective team: Team B.')).toBeVisible()
    expect(screen.getByText('Manual: Team B')).toBeVisible()
    const mutation = fetchMock.mock.calls.find(([, options]) => options?.method === 'PATCH')!
    expect(String(mutation[0])).toMatch(/\/matches\/1\/tracks\/3\/team$/)
    expect(JSON.parse(String(mutation[1]?.body))).toEqual({ team: 'team_b' })
    expect(requests(/\/team-analytics$/).length).toBeGreaterThan(tacticalRequests)
    await openTab('Team Tactics')
    expect(await screen.findByText('Team assignments changed. Regenerate team tactical analytics.')).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Team A' })).not.toBeInTheDocument()
    await openTab('Tracks')
    expect(await screen.findByRole('button', { name: 'View Track 3' })).toBeVisible()
    expect(requests(/\/player-analytics/)).toHaveLength(physicalRequests)
    await openTab('Team Assignments')
    fireEvent.click(await screen.findByRole('button', { name: 'Clear Track 3 override' }))
    expect(await screen.findByText('Saved Track 3 assignment. Effective team: Team A.')).toBeVisible()
    const last = fetchMock.mock.calls.filter(([, options]) => options?.method === 'PATCH').at(-1)!
    expect(JSON.parse(String(last[1]?.body))).toEqual({ team: null })
    expect(screen.queryByRole('button', { name: 'Clear Track 3 override' })).not.toBeInTheDocument()
  })
  it('keeps automatic/effective labels unchanged while saving and on a rejected mutation', async () => {
    let finish!: (response: Response) => void
    fetchMock.mockImplementation((input, options) => options?.method === 'PATCH'
      ? new Promise((resolve) => { finish = resolve }) : defaultApi(input, options))
    renderPage(); await openTab('Team Assignments')
    fireEvent.change(await screen.findByLabelText('Override Track 17'), { target: { value: 'team_a' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Track 17 override' }))
    expect(await screen.findByText('Saving Track 17 assignment…')).toBeVisible()
    expect(screen.queryByText('Manual: Team A')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Override Track 3')).toBeDisabled()
    finish(json({ detail: 'This match is read-only.' }, 403))
    expect(await screen.findByRole('alert')).toHaveTextContent('Assignment was not saved. This match is read-only.')
    expect(screen.queryByText(/Saved Track/)).not.toBeInTheDocument()
    expect(screen.queryByText('Manual: Team A')).not.toBeInTheDocument()
    expect(requests(/\/team-analytics$/)).toHaveLength(1)
  })
})

describe('availability and queued analytics', () => {
  it('shows missing prerequisites and missing analytics rather than fabricated zero metrics', async () => {
    state.missingPlayers = state.missingTactics = state.missingTrajectories = true
    renderPage()
    expect(await screen.findByText('Track analytics have not been generated yet.')).toBeVisible()
    expect(await screen.findByText('Team tactical analytics have not been generated yet.')).toBeVisible()
    expectMetric(panel('Analysis overview'), 'Analyzed tracks', 'Unavailable')
    expect(screen.getByText(/Current trajectory cleaning must be completed first/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Generate Track Analytics' })).toBeDisabled()
  })
  it('requires team assignments for team tactics while leaving physical analytics available', async () => {
    state.assignments = []; renderPage()
    expect(await screen.findByText(/Current team assignments are required/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Generate Team Tactical Analytics' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate Track Analytics' })).toBeEnabled()
  })
  it.each([['Track Analytics', 'player-analytics'], ['Team Tactical Analytics', 'team-tactical-analytics']] as const)('explicitly queues %s and prevents overlapping jobs', async (type, endpoint) => {
    renderPage()
    const button = await screen.findByRole('button', { name: `Generate ${type}` })
    await waitFor(() => expect(button).toBeEnabled())
    fireEvent.click(button)
    await waitFor(() => expect(requests(new RegExp(`/jobs/${endpoint}$`))).toHaveLength(1))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Generate Track Analytics' })).toBeDisabled())
    expect(screen.getByRole('button', { name: 'Generate Team Tactical Analytics' })).toBeDisabled()
  })
  it('polls real progress and refreshes physical results once a job completes', async () => {
    // Fake timers drive the 2 s job poll; shouldAdvanceTime keeps Testing Library's own waits running.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    state.jobs = [{ ...fixture.job, id: 13, status: 'running', current_stage: 'reading_trajectories', progress_percent: 42 }]
    renderPage()
    const progress = await screen.findByRole('progressbar', { name: 'Track analytics progress' })
    expect(progress).toHaveAttribute('value', '42')
    expect(screen.getByText('Stage: reading trajectories')).toBeVisible()
    await waitFor(() => expect(requests(/\/player-analytics\?/)).toHaveLength(1))
    state.jobs = [{ ...state.jobs[0]!, status: 'completed', progress_percent: 100, current_stage: 'completed' }]
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    await waitFor(() => expect(requests(/\/player-analytics\?/)).toHaveLength(2))
    expect(screen.queryByRole('progressbar', { name: 'Track analytics progress' })).not.toBeInTheDocument()
    const terminalRequests = requests(/\/jobs\?/).length
    await act(async () => { await vi.advanceTimersByTimeAsync(2200) })
    expect(requests(/\/jobs\?/)).toHaveLength(terminalRequests)
  })
  it('blocks analytics and report starts while a video upload is in flight', async () => {
    fetchMock.mockImplementation((input, options) => options?.method === 'PUT' ? new Promise<Response>(() => undefined) : defaultApi(input, options))
    renderPage('/matches/1')
    fireEvent.click(await screen.findByRole('button', { name: 'Replace Video' }))
    fireEvent.change(screen.getByLabelText('Replacement video file'), { target: { files: [new File(['fixture'], 'new.mp4', { type: 'video/mp4' })] } })
    fireEvent.click(screen.getByRole('button', { name: 'Upload replacement' }))
    await screen.findByRole('button', { name: 'Uploading…' })
    fireEvent.click(screen.getByRole('link', { name: 'View Analytics' }))
    await waitFor(() => expectMetric(panel('Analysis overview'), 'Analyzed tracks', '2'))
    expect(screen.getAllByText('Wait for the video upload to finish.')).toHaveLength(3)
    expect(screen.getByRole('button', { name: 'Generate Track Analytics' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate Team Tactical Analytics' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate PDF Report' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate annotated video' })).toBeDisabled()
  })
  it('does not submit duplicate analytics jobs while the first request is pending', async () => {
    let finish!: (response: Response) => void
    fetchMock.mockImplementation((input, options) => options?.method === 'POST'
      ? new Promise((resolve) => { finish = resolve }) : defaultApi(input, options))
    renderPage()
    const button = await screen.findByRole('button', { name: 'Generate Track Analytics' })
    await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    expect(await screen.findByRole('button', { name: 'Submitting…' })).toBeDisabled()
    fireEvent.click(button)
    expect(fetchMock.mock.calls.filter(([, options]) => options?.method === 'POST')).toHaveLength(1)
    finish(json({ ...fixture.job, id: 13, status: 'queued', progress_percent: 0 }, 202))
    await screen.findByRole('button', { name: 'Generate Track Analytics' })
  })
  it('shows safe job failures and retries through the existing job API', async () => {
    state.jobs = [{ ...fixture.job, status: 'failed', error_message: 'Source changed. Regenerate analytics.' }]
    renderPage()
    expect(await screen.findByText('Source changed. Regenerate analytics.')).toBeVisible()
    const retry = await screen.findByRole('button', { name: 'Retry Track analytics job 11' })
    await waitFor(() => expect(retry).toBeEnabled()); fireEvent.click(retry)
    await waitFor(() => expect(requests(/\/jobs\/11\/retry$/)).toHaveLength(1))
  })
  it('reports queue failure without claiming generation succeeded', async () => {
    fetchMock.mockImplementation((input, options) => options?.method === 'POST'
      ? Promise.resolve(json({ detail: 'Do not show internal server trace /storage/private.csv' }, 503)) : defaultApi(input, options))
    renderPage()
    const button = await screen.findByRole('button', { name: 'Generate Track Analytics' })
    await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('The processing queue is unavailable.')
    expect(screen.queryByText(/private.csv/)).not.toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })
  it('reports a busy database as busy, not as a queue outage', async () => {
    const busy = new Response(JSON.stringify({ detail: 'The database is busy. Try again in a moment.' }),
      { status: 503, headers: { 'Content-Type': 'application/json', 'Retry-After': '1' } })
    fetchMock.mockImplementation((input, options) => options?.method === 'POST' ? Promise.resolve(busy) : defaultApi(input, options))
    renderPage()
    const button = await screen.findByRole('button', { name: 'Generate Track Analytics' })
    await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The database is busy. Try again in a moment.')
    expect(alert).not.toHaveTextContent('queue')
  })
  it('removes displayed stale metrics on refresh', async () => {
    renderPage(); await openTab('Tracks')
    await screen.findByRole('button', { name: 'View Track 3' })
    fetchMock.mockImplementation((input, options) => String(input).includes('/player-analytics')
      ? Promise.resolve(json({ detail: 'Player analytics are stale after source replacement.' }, 409)) : defaultApi(input, options))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh analytics' }))
    await openTab('Tracks')
    expect(await screen.findByText('Track analytics need to be regenerated.')).toBeVisible()
    expect(screen.queryByText('123.5 m')).not.toBeInTheDocument()
  })
  it('refreshes only analytics and report results, keeping the open tab and selected track', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    await screen.findByRole('region', { name: 'Track 3 details' })
    const players = requests(/\/player-analytics\?/).length, sources = requests(/\/matches\/1\/(video|jobs)(\?|$)/).length
    fireEvent.click(screen.getByRole('button', { name: 'Refresh analytics' }))
    // Reset queries refetch synchronously: analytics reload, the video and jobs do not.
    expect(requests(/\/player-analytics\?/).length).toBeGreaterThan(players)
    expect(requests(/\/matches\/1\/(video|jobs)(\?|$)/)).toHaveLength(sources)
    // Let the reset render (TanStack notifies on a zero-delay timer), then check nothing was unmounted.
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
    expect(screen.getByRole('tab', { name: 'Tracks' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByRole('region', { name: 'Track 3 details' })).toBeVisible()
  })
})


describe('analytics workspace', () => {
  const overview = () => panel('Analysis overview')
  const resultRow = (name: string) => within(overview().getByText(name).closest('li')!)

  it('summarises current results with backend values and links to each section', async () => {
    renderPage()
    await waitFor(() => expectMetric(overview(), 'Analyzed tracks', '2'))
    expectMetric(overview(), 'Cleaned observations', '16')
    expectMetric(overview(), 'Observed frames', '4')
    expect(resultRow('Team assignments').getByText('2 tracks · Team A 1 · Team B 0 · Unknown 1 · 0 manual overrides')).toBeVisible()
    expect(resultRow('Cleaned trajectories').getByText('Available')).toBeVisible()
    expect(screen.getByText('No active processing job')).toBeVisible()
    for (const [label, value] of [['Partially observed', '1 of 2'], ['Speed measured', '1 of 2'], ['Tracks with sprints', '1 of 2']]) {
      expectMetric(panel('At a glance'), label!, value!)
    }
    expectMetric(within(screen.getByRole('article', { name: 'Team B' })), 'Valid snapshots', '4')
    fireEvent.click(resultRow('Team tactical analytics').getByRole('button', { name: 'Open Team Tactics' }))
    expect(screen.getByRole('tab', { name: 'Team Tactics' })).toHaveAttribute('aria-selected', 'true')
  })
  it('keeps missing and stale results unavailable instead of showing zero', async () => {
    state.missingTrajectories = true; state.stale = true
    renderPage()
    expect(await screen.findByText('Team tactical analytics need to be regenerated.')).toBeVisible()
    expect(resultRow('Team tactical analytics').getByText('Needs regeneration')).toBeVisible()
    expect(resultRow('Cleaned trajectories').getByText('Not generated')).toBeVisible()
    expect(resultRow('Cleaned trajectories').getByText('Current cleaned trajectories are required.')).toBeVisible()
    expectMetric(overview(), 'Cleaned observations', 'Unavailable')
    expectMetric(overview(), 'Observed frames', 'Unavailable')
    expect(screen.queryByRole('article', { name: 'Team A' })).not.toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Team tactical analytics processing' })).getByText('Needs regeneration')).toBeVisible()
  })
  it('keeps the chosen track and sort order when switching tabs', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.change(await screen.findByLabelText('Sort current page'), { target: { value: 'total_distance_metres' } })
    fireEvent.click(screen.getByRole('button', { name: 'View Track 3' }))
    await screen.findByRole('button', { name: 'View Track 3 heatmap' })
    await openTab('Overview'); await openTab('Tracks')
    expect(screen.getByLabelText('Sort current page')).toHaveValue('total_distance_metres')
    expect(await screen.findByRole('region', { name: 'Track 3 details' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'View Track 3' })).toHaveAttribute('aria-pressed', 'true')
    expect(requests(/\/player-analytics\?/)).toHaveLength(1)
  })
  it('wraps arrow-key tab navigation and links each tab to its panel', async () => {
    renderPage()
    const first = await screen.findByRole('tab', { name: 'Overview' })
    first.focus(); fireEvent.keyDown(first, { key: 'ArrowLeft' })
    const last = screen.getByRole('tab', { name: 'Ball & Events' })
    expect(last).toHaveFocus(); expect(last).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel')).toHaveAttribute('id', last.getAttribute('aria-controls'))
    fireEvent.keyDown(last, { key: 'ArrowRight' })
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveFocus()
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Overview', 'Tracks', 'Players', 'Team Tactics', 'Heatmap', 'Team Assignments', 'Ball & Events'])
  })
  it('keeps the dashboard mounted and reports a failed background refresh inline', async () => {
    renderPage(); await openTab('Tracks')
    fireEvent.click(await screen.findByRole('button', { name: 'View Track 3' }))
    await screen.findByRole('button', { name: 'View Track 3 heatmap' })
    fetchMock.mockImplementation((input, options) => /^\/api\/matches\/1(\/video|\/jobs)?$/.test(new URL(String(input), 'http://localhost').pathname)
      ? Promise.resolve(json({ detail: 'Unavailable.' }, 503)) : defaultApi(input, options))
    await returnToTab()
    // Match, video and job refreshes each fail; their last data stays on screen.
    await waitFor(() => expect(screen.getAllByText('The server could not complete the request. Please try again.')).toHaveLength(3))
    expect(screen.getByRole('tab', { name: 'Tracks' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('region', { name: 'Track 3 details' })).toBeVisible()
  })
  it('keeps a loaded result version without refetching or remounting when the browser tab regains focus', async () => {
    renderPage(); await openTab('Team Tactics')
    const values = (await screen.findByText('View chart values')).closest('details')!
    values.open = true
    const results = /\/(player-analytics|team-analytics|team-assignments|trajectories|report)/
    const before = requests(results).length, jobs = requests(/\/jobs\?/).length
    await returnToTab()
    // Match, video and jobs still refresh; an unchanged result version is neither reloaded nor hidden.
    await waitFor(() => expect(requests(/\/jobs\?/).length).toBeGreaterThan(jobs))
    expect(requests(results)).toHaveLength(before)
    expect(screen.getByText('View chart values').closest('details')).toBe(values)
    expect(values.open).toBe(true)
  })
  it('shows genuine job warnings, retries and the current output state', async () => {
    state.jobs = [{ ...fixture.job, status: 'completed_with_warnings', warning_message: 'Short fragments were excluded.', retry_count: 2 }]
    fetchMock.mockImplementation((input, options) => String(input).includes('/player-analytics?')
      ? Promise.resolve(json({ detail: 'Player analytics are stale after source replacement.' }, 409)) : defaultApi(input, options))
    renderPage()
    const card = within(await screen.findByRole('article', { name: 'Track analytics processing' }))
    expect(card.getByText('Completed with warnings')).toBeVisible()
    expect(card.getByText('Job #11 · 100% · Retries: 2')).toBeVisible()
    expect(card.getByText('Short fragments were excluded.')).toBeVisible()
    expect(await card.findByText('Needs regeneration')).toBeVisible()
  })
})

describe('experimental ball tracking and match events', () => {
  const EVENTS_TABLE = 'Experimental inferred events in time order'
  /** The value of a metric whose label also names a table row or filter option. */
  const term = (region: ReturnType<typeof within>, label: string) => region.getAllByText(label).find((element: HTMLElement) => element.tagName === 'DT')?.nextElementSibling
  it('loads only on its tab and shows backend ball, possession and event values as experimental', async () => {
    renderPage()
    await waitFor(() => expectMetric(panel('Analysis overview'), 'Analyzed tracks', '2'))
    expect(requests(/\/(ball|events)(\/|\?|$)/)).toHaveLength(0)
    await openTab('Ball & Events')
    expect(await screen.findByRole('heading', { name: 'Ball and events (experimental)' })).toBeVisible()
    expect(screen.getByText(/have not been checked against recorded match events/)).toBeVisible()
    const ball = panel('Ball track')
    await waitFor(() => expectMetric(ball, 'Ball located', '68.0%'))
    expect(ball.getByText('102 of 150 sampled frames.')).toBeVisible()
    expectMetric(ball, 'On the pitch', '97')
    expect(ball.getByText('yolo11n.pt at 1280 px')).toBeVisible()
    expect(ball.queryByText(/were left out/)).not.toBeInTheDocument() // Saved before that filter.
    const events = panel('Possession and events')
    await waitFor(() => expect(term(events, 'Possession coverage')).toHaveTextContent('75.0%'))
    expect(term(events, 'Passes')).toHaveTextContent('2')
    expect(term(events, 'Shot candidates')).toHaveTextContent('1')
    expect(term(events, 'Controlled')).toHaveTextContent('50 · 33.3%')
    expect(events.getByText('Team A 66.7%')).toBeVisible()
    const teams = within(events.getByRole('table', { name: 'Experimental possession and event counts by team' }))
    expect(teams.getByRole('row', { name: /Turnovers won/ })).toHaveTextContent('Turnovers won11')
    const rows = within(await screen.findByRole('table', { name: EVENTS_TABLE })).getAllByRole('row').slice(1)
    expect(rows.map((row) => within(row).getByRole('rowheader').textContent)).toEqual(['0:00.4', '0:01.6', '1:05.4'])
    expect(within(rows[0]!).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['Pass', 'Team A', 'Track 3', 'Track 5', '10.2 m', '80.0%', '—Not applicable'])
    expect(within(rows[1]!).getAllByRole('cell')[3]).toHaveTextContent('Track 17Team B')
    expect(within(rows[2]!).getAllByRole('cell').at(-1)).toHaveTextContent('18.3 m/s, 10.0 m from goal')
    expect(requests(/\/events\/items\?/).map(([url]) => new URL(String(url), 'http://localhost').searchParams.has('event_type'))).toEqual([false])
  })
  it('says how many ball candidates the stationary filter left out', async () => {
    const summary = { ...fixture.ball.summary, stationary_seconds: 60, stationary_candidates: 2580 }
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/ball')
      ? Promise.resolve(json({ ...fixture.ball, summary })) : defaultApi(input, options))
    renderPage(); await openTab('Ball & Events')
    expect(await panel('Ball track').findByText('2,580 ball candidates were left out where something stayed in one place '
      + 'for 60 s or longer, such as a spare ball or a marker.')).toBeVisible()
  })
  it('filters inferred events by type through the API and says when none were inferred', async () => {
    fetchMock.mockImplementation((input, options) => String(input).includes('event_type=turnover')
      ? Promise.resolve(json({ items: [], total: 0, offset: 0, limit: 25 })) : defaultApi(input, options))
    renderPage(); await openTab('Ball & Events')
    await screen.findByRole('table', { name: EVENTS_TABLE })
    fireEvent.change(screen.getByLabelText('Event type'), { target: { value: 'shot' } })
    await waitFor(() => expect(within(screen.getByRole('table', { name: EVENTS_TABLE })).getAllByRole('row')).toHaveLength(2))
    expect(screen.getByRole('table', { name: EVENTS_TABLE })).toHaveTextContent('Shot candidate')
    expect(requests(/event_type=shot/)).toHaveLength(1)
    fireEvent.change(screen.getByLabelText('Event type'), { target: { value: 'turnover' } })
    expect(await screen.findByText('No turnovers were inferred in this result.')).toBeVisible()
  })
  it('rejects an event page when a different events publication appears during loading', async () => {
    let summaries = 0
    fetchMock.mockImplementation((input, options) => String(input).endsWith('/events')
      ? Promise.resolve(json({ ...fixture.events, job_id: ++summaries === 1 ? 15 : 99 })) : defaultApi(input, options))
    renderPage(); await openTab('Ball & Events')
    expect(await screen.findByText('Match events changed. Refresh analytics to load the current result.')).toBeVisible()
    expect(screen.queryByRole('table', { name: EVENTS_TABLE })).not.toBeInTheDocument()
  })
  it('keeps missing results unavailable and explains what match events need', async () => {
    state.missingBall = true; state.assignments = []
    renderPage(); await openTab('Ball & Events')
    expect(await screen.findByText('Ball tracking results have not been generated yet.')).toBeVisible()
    expect(await screen.findByText('Match events have not been generated yet.')).toBeVisible()
    expect(screen.queryByText('Ball located')).not.toBeInTheDocument()
    expect(await screen.findByText('Match events need a current ball track and current team assignments.')).toBeVisible()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Track the Ball' })).toBeEnabled())
    expect(screen.getByRole('button', { name: 'Infer Match Events' })).toBeDisabled()
    expect(within(screen.getByRole('article', { name: 'Ball tracking (experimental) processing' })).getByText('Not generated')).toBeVisible()
  })
  it.each([['Track the Ball', 'ball-tracking'], ['Infer Match Events', 'match-events']] as const)('explicitly queues %s and prevents overlapping jobs', async (label, endpoint) => {
    renderPage(); await openTab('Ball & Events')
    const button = await screen.findByRole('button', { name: label })
    await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    await waitFor(() => expect(requests(new RegExp(`/jobs/${endpoint}$`))).toHaveLength(1))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Track the Ball' })).toBeDisabled())
    expect(screen.getByRole('button', { name: 'Infer Match Events' })).toBeDisabled()
  })
  it('shows a failed ball-tracking job and retries it through the job API', async () => {
    state.jobs = [{ ...fixture.job, id: 21, job_type: 'ball_tracking', status: 'failed', error_message: 'The ball detector could not be loaded.' }, ...state.jobs]
    renderPage(); await openTab('Ball & Events')
    const card = within(await screen.findByRole('article', { name: 'Ball tracking (experimental) processing' }))
    expect(card.getByText('The ball detector could not be loaded.')).toBeVisible()
    const retry = card.getByRole('button', { name: 'Retry Ball tracking (experimental) job 21' })
    await waitFor(() => expect(retry).toBeEnabled()); fireEvent.click(retry)
    await waitFor(() => expect(requests(/\/jobs\/21\/retry$/)).toHaveLength(1))
  })
  it('asks for match events to be regenerated after a team assignment changes', async () => {
    renderPage(); await openTab('Ball & Events')
    await screen.findByRole('table', { name: EVENTS_TABLE })
    await openTab('Team Assignments')
    fireEvent.change(await screen.findByLabelText('Override Track 3'), { target: { value: 'team_b' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Track 3 override' }))
    await screen.findByText('Saved Track 3 assignment. Effective team: Team B.')
    await openTab('Ball & Events')
    expect(await screen.findByText('Match events need to be regenerated.')).toBeVisible()
    expect(screen.queryByRole('table', { name: EVENTS_TABLE })).not.toBeInTheDocument()
    await waitFor(() => expectMetric(panel('Ball track'), 'Ball located', '68.0%'))
  })
  it('gives Club Management read-only ball and event results', async () => {
    state.role = 'club_management'; renderPage(); await openTab('Ball & Events')
    expect(await screen.findByText(/Read-only results/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Track the Ball' })).not.toBeInTheDocument()
    await waitFor(() => expectMetric(panel('Ball track'), 'Ball located', '68.0%'))
  })
})

describe('honest observed coverage', () => {
  it('displays the backend percentage without recomputing it and labels a short fragment', () => {
    render(<HeatmapView data={{ ...fixture.heatmap, total_occupancy_seconds: 12, observed_coverage_percent: 4.1,
      coverage_warning: 'Short track fragment (under 15 seconds); this is not complete player positioning.' }} />)
    expect(screen.getByText('12.0 s / 300.0 s')).toBeVisible()
    expect(screen.getByText('4.1%')).toBeVisible()
    expect(screen.getByText(/Short track fragment/)).toBeVisible()
  })
  it('keeps coverage visible for empty heatmaps and unknown video duration', () => {
    render(<HeatmapView data={{ ...fixture.heatmap, cells: [], total_occupancy_seconds: 0,
      video_duration_seconds: null, observed_coverage_percent: null, coverage_warning: 'No usable observed intervals.' }} />)
    expect(screen.getByText('0.0 s / Unavailable')).toBeVisible()
    expect(screen.getByText('Unavailable')).toBeVisible()
    expect(screen.getByText(/No observed heatmap occupancy/)).toBeVisible()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })
})

describe('pitch visualisations', () => {
  it('lists the most occupied backend cells with readable bounds and a stepped legend', () => {
    render(<HeatmapView data={{ ...fixture.heatmap, cells: [...fixture.heatmap.cells,
      { track_id: 3, x_bin: 0, y_bin: 3, x_min: 0, x_max: 10, y_min: 15, y_max: 56.666666666666664, occupancy_seconds: 0, occupancy_fraction: 0 }] }} />)
    const items = screen.getByText('Most occupied cells').nextElementSibling!.querySelectorAll('li')
    expect([...items].map((item) => item.textContent)).toEqual(['X 30–40 m, Y 0–5 m52.0 s · 80.0%', 'X 10–20 m, Y 10–15 m13.0 s · 20.0%', 'X 0–10 m, Y 15–56.7 m0.0 s · 0.0%'])
    expect(screen.getByLabelText('Occupancy intensity legend')).toHaveTextContent('< 25% of peak25–50%50–75%75–100%Peak cell')
  })
  it('splits centroid paths at insufficient snapshots without interpolating', () => {
    expect(centroidSegments(fixture.seriesA).map((segment) => segment.map((point) => point.frame))).toEqual([[0], [60, 90]])
    expect(centroidSegments([{ ...fixture.snapshot, frame_number: 60 }, { ...fixture.snapshot, centroid_y: null, frame_number: 30 }, fixture.snapshot])
      .map((segment) => segment.map((point) => [point.frame, point.x, point.y]))).toEqual([[[0, 14.25, 8.5]], [[60, 14.25, 8.5]]])
  })
  it('never bridges frames that have no observation at all', () => {
    const at = (frame_number: number) => ({ ...fixture.snapshot, frame_number })
    // Cadence 5: frame 15 has no row, so frames 10 and 20 are not connected.
    expect(centroidSegments([0, 5, 10, 20, 25].map(at)).map((segment) => segment.map((point) => point.frame)))
      .toEqual([[0, 5, 10], [20, 25]])
    expect(centroidSegments([0, 1, 2].map(at))).toHaveLength(1)
  })
  it('states how the raw maximum and the sustained peak were measured', () => {
    expect(speedBasis(0.2)).toBe('Fastest single movement window of at least 0.2 s. Raw: one jumpy foot point can inflate it.')
    expect(speedBasis(0)).toBe('Fastest interval between consecutive observations. Raw: one jumpy foot point can inflate it.')
    expect(speedBasis(undefined)).toBeUndefined()
    expect(peakBasis(1)).toBe('Highest mean speed over at least 1 s of continuous measured movement.')
    expect(peakBasis(null)).toBe('Not calculated for this saved result. Regenerate track analytics to calculate it.')
  })
  it('never presents an undecidable sprint as a measured zero', () => {
    expect(sprintText({ valid_interval_count: 0, sprint_count: 0, sprint_eligible: false })).toBe('Unavailable')
    expect(sprintText({ valid_interval_count: 4, sprint_count: 0, sprint_eligible: false })).toBe('Insufficient coverage')
    expect(sprintText({ valid_interval_count: 40, sprint_count: 0, sprint_eligible: true })).toBe('0')
    expect(sprintText({ valid_interval_count: 40, sprint_count: 2 })).toBe('2')
  })
  it('draws each team centroid path for the loaded series window on the match pitch', async () => {
    renderPage(); await openTab('Team Tactics')
    const map = await screen.findByRole('img', { name: 'Team centroid paths for snapshots 1–4 on a 40 by 20 metre pitch' })
    expect(map).toHaveAttribute('viewBox', '0 0 40 20')
    expect(map.querySelectorAll('polyline')).toHaveLength(3)
    expect(screen.getByText('Team A: 3 positions in 2 continuous runs')).toBeVisible()
    expect(screen.getByText('Team B: 4 positions in 1 continuous run')).toBeVisible()
    expect(requests(/\/series\?/)).toHaveLength(2)
  })
})

