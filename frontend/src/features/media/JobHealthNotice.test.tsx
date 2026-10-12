import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppProviders } from '../../components/AppProviders'
import { setAccessToken } from '../auth/tokenStorage'
import { jobHealthMessage } from './jobHealth'
import { JobHealthNotice, WorkerStatusNotice } from './JobHealthNotice'
import type { JobHealth, ProcessingJob, SystemStatus } from './types'

const NOW = Date.parse('2026-10-12T12:00:00Z')
const minutesAgo = (minutes: number) => new Date(NOW - minutes * 60000).toISOString()
const health = (changes: Partial<JobHealth>): JobHealth => ({ state: 'ok', reason: null, waiting_since: minutesAgo(1),
  stale_after_seconds: 600, can_cancel: true, recovery_action: 'cancel', ...changes })
const job = (changes: Partial<ProcessingJob>): ProcessingJob => ({ id: 13, match_id: 1, video_id: 2, job_type: 'player_detection',
  status: 'queued', progress_percent: 0, current_stage: 'queued', created_by_user_id: 1, started_at: null, finished_at: null,
  error_message: null, warning_message: null, retry_count: 0, created_at: minutesAgo(18), updated_at: minutesAgo(18), ...changes })
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const fetchMock = vi.fn<typeof fetch>()
// AppProviders loads the signed-in user, so count only the requests under test.
const calls = (pattern: RegExp) => fetchMock.mock.calls.filter(([url]) => pattern.test(String(url)))
function api(routes: Record<string, () => Response>) {
  fetchMock.mockImplementation((input) => {
    const path = new URL(String(input), 'http://localhost').pathname
    if (path === '/api/auth/me') return Promise.resolve(json({ id: 1, email: 'coach@example.com', full_name: 'Coach', roles: ['coach'],
      is_active: true, created_at: minutesAgo(60), updated_at: minutesAgo(60) }))
    const route = routes[path]
    return Promise.resolve(route ? route() : json({ detail: 'Unexpected test request' }, 404))
  })
}
const ready = (changes: Partial<SystemStatus>): SystemStatus => ({ status: 'ready', api: 'ok', database: 'ok', redis: 'ok',
  worker: { status: 'available', count: 1, busy: 0, last_heartbeat_seconds_ago: 2 }, ...changes })

beforeEach(() => {
  setAccessToken('job-health-test-token')
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { vi.unstubAllGlobals(); setAccessToken(null) })

describe('job health messages', () => {
  it('explains each stale or delayed reason with the elapsed wait', () => {
    const queued = (reason: JobHealth['reason'], state: JobHealth['state'] = 'stale') =>
      jobHealthMessage(job({ health: health({ state, reason, waiting_since: minutesAgo(18) }) }), NOW)
    expect(queued('no_worker')).toBe('Queued for 18 minutes. No active worker appears to be processing this job.')
    expect(queued('worker_busy', 'delayed')).toBe('Queued for 18 minutes. A worker is busy with other processing; this job starts when it is free.')
    expect(queued('not_claimed')).toMatch(/^Queued for 18 minutes\. An idle worker has not claimed it/)
    expect(queued('queue_unreachable')).toBe('Queued for 18 minutes. The processing queue cannot be reached.')
    const running = job({ status: 'running', health: health({ state: 'stale', reason: 'no_progress', waiting_since: minutesAgo(1),
      recovery_action: 'abandon' }) })
    expect(jobHealthMessage(running, NOW)).toBe('No progress reported for 1 minute. The worker may have stopped. Mark the job abandoned, then retry it.')
  })
  it('stays silent for healthy, terminal or legacy jobs', () => {
    expect(jobHealthMessage(job({ health: health({}) }), NOW)).toBeNull()
    expect(jobHealthMessage(job({ status: 'failed', health: null }), NOW)).toBeNull()
    expect(jobHealthMessage(job({}), NOW)).toBeNull()
  })
})

describe('job recovery action', () => {
  it('offers recovery only when the backend permits it and the user can manage the match', () => {
    const stale = job({ health: health({ state: 'stale', reason: 'no_worker', waiting_since: new Date().toISOString() }) })
    const { rerender } = render(<AppProviders><JobHealthNotice job={stale} matchId={1} canManage={false} /></AppProviders>)
    expect(screen.queryByRole('button', { name: /Cancel queued job/ })).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('No active worker appears to be processing this job.')
    const running = job({ status: 'running', health: health({ state: 'ok', can_cancel: false, recovery_action: null }) })
    rerender(<AppProviders><JobHealthNotice job={running} matchId={1} canManage /></AppProviders>)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
  it('cancels a queued job after an inline confirmation, sending the optional reason', async () => {
    api({ '/api/jobs/13/cancel': () => json(job({ status: 'cancelled', health: null })) })
    const stale = job({ health: health({ state: 'stale', reason: 'no_worker' }) })
    render(<AppProviders><JobHealthNotice job={stale} matchId={1} canManage /></AppProviders>)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel queued job' }))
    expect(calls(/\/cancel$/)).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Keep job' }))
    expect(screen.queryByRole('button', { name: 'Keep job' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel queued job' }))
    fireEvent.change(screen.getByLabelText('Reason (optional)'), { target: { value: 'Worker was down' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: cancel queued job' }))
    await waitFor(() => expect(calls(/\/cancel$/)).toHaveLength(1))
    const [url, options] = calls(/\/cancel$/)[0]!
    expect(String(url)).toMatch(/\/api\/jobs\/13\/cancel$/)
    expect(options?.method).toBe('POST')
    expect(JSON.parse(String(options?.body))).toEqual({ reason: 'Worker was down' })
  })
  it('labels a stale running job as abandoned and shows backend refusals', async () => {
    api({ '/api/jobs/13/cancel': () => json({ detail: 'The job changed while it was being cancelled. Refresh and try again.' }, 409) })
    const stale = job({ status: 'running', health: health({ state: 'stale', reason: 'no_progress', recovery_action: 'abandon' }) })
    render(<AppProviders><JobHealthNotice job={stale} matchId={1} canManage /></AppProviders>)
    fireEvent.click(screen.getByRole('button', { name: 'Mark job abandoned' }))
    expect(screen.getByText(/partial output stays unpublished/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm: mark job abandoned' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The job changed while it was being cancelled.')
  })
})

describe('worker availability banner', () => {
  it.each([
    [ready({ status: 'degraded', worker: { status: 'unavailable', count: 0, busy: 0, last_heartbeat_seconds_ago: null } }),
      'No processing worker is currently available. Queued jobs wait until a worker starts.'],
    [ready({ status: 'degraded', redis: 'unavailable', worker: { status: 'unknown', count: 0, busy: 0, last_heartbeat_seconds_ago: null } }),
      'The processing queue cannot be reached. New jobs cannot be queued and queued jobs will not start until it is restored.'],
  ])('warns when processing cannot run', async (status, text) => {
    api({ '/api/health/ready': () => json(status) })
    render(<AppProviders><WorkerStatusNotice /></AppProviders>)
    expect(await screen.findByRole('status')).toHaveTextContent(text)
    expect(calls(/\/api\/health\/ready$/)).toHaveLength(1)
  })
  it('stays hidden while a worker is available or the status is unknown', async () => {
    api({ '/api/health/ready': () => json(ready({})) })
    const { unmount } = render(<AppProviders><WorkerStatusNotice /></AppProviders>)
    await waitFor(() => expect(calls(/\/health\/ready$/)).toHaveLength(1))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    unmount()
    api({ '/api/health/ready': () => json({ detail: 'Database unavailable' }, 503) })
    render(<AppProviders><WorkerStatusNotice /></AppProviders>)
    await waitFor(() => expect(calls(/\/health\/ready$/)).toHaveLength(2))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
