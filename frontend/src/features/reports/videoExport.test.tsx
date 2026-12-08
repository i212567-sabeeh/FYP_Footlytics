import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setAccessToken } from '../auth/tokenStorage'
import { job as fixtureJob } from '../analytics/__fixtures__/analytics'
import type { ProcessingJob } from '../media/types'
import { VideoExportPanel } from './VideoExportPanel'
import type { VideoExportStatus } from './api'

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const empty: VideoExportStatus = { available: false, current: false, stale: false, job_id: null, summary: null, ball_available: false }
const current: VideoExportStatus = { available: true, current: true, stale: false, job_id: 41, ball_available: true,
  summary: { generated_at: '2026-12-08T12:00:00Z', frame_count: 900, width: 1280, height: 720, fps: 25, duration_seconds: 36, codec: 'h264',
    size_bytes: 3 * 1024 * 1024, tracking_job_id: 12, tracks_drawn: 18, labelled_tracks: 18, named_tracks: 4, held_frames: 0,
    ball_trail: false, ball_job_id: null, ball_frames: 0 } }
const exportJob: ProcessingJob = { ...fixtureJob, id: 41, job_type: 'video_export', status: 'running', current_stage: 'drawing_video', progress_percent: 37 }
const fetchMock = vi.fn<typeof fetch>()
const createUrl = vi.fn<(blob: Blob) => string>(() => 'blob:video-download')
let status: VideoExportStatus
let jobs: ProcessingJob[]
let fileResponse: () => Response
let downloads: string[]

function panel({ canManage = true }: { canManage?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><VideoExportPanel matchId={1} version="fixture" jobs={jobs} canManage={canManage} /></QueryClientProvider>)
}
const posts = () => fetchMock.mock.calls.filter(([, options]) => options?.method === 'POST').map(([input]) => String(input))

beforeEach(() => {
  status = { ...empty }; jobs = []; downloads = []
  fileResponse = () => new Response('synthetic mp4 bytes', { headers: { 'Content-Type': 'video/mp4' } })
  setAccessToken('video-export-test-token')
  createUrl.mockClear()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createUrl
    static revokeObjectURL = vi.fn()
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push(this.download)
    expect(this.href).toBe('blob:video-download')
  })
  fetchMock.mockReset().mockImplementation(async (input, options) => {
    const path = String(input)
    if (options?.method === 'POST') return json(exportJob, 202)
    if (path.endsWith('/video-export')) return json(status)
    if (path.endsWith('/video-export/file')) return fileResponse()
    return json({ detail: 'Unexpected fixture request' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); setAccessToken(null) })

describe('annotated video export', () => {
  it('starts only from Generate, and offers the ball trail only with a current ball track', async () => {
    panel()
    expect(await screen.findByText('No annotated video generated yet.')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Annotated video' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Download annotated video' })).toBeDisabled()
    const trail = screen.getByRole('checkbox', { name: /Draw the experimental ball trail/ })
    expect(trail).toBeDisabled()
    expect(screen.getByText('Needs a current ball track. Run ball tracking on the Ball & Events tab first.')).toBeVisible()
    expect(posts()).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Generate annotated video' }))
    await waitFor(() => expect(posts()).toEqual(['/api/matches/1/jobs/video-export']))
    expect(fetchMock).toHaveBeenCalledWith('/api/matches/1/jobs/video-export', expect.objectContaining({ headers: expect.objectContaining({ Authorization: 'Bearer video-export-test-token' }) }))
  })

  it('asks for the ball trail when it is chosen', async () => {
    status = { ...empty, ball_available: true }
    panel()
    const trail = await screen.findByRole('checkbox', { name: /Draw the experimental ball trail/ })
    await waitFor(() => expect(trail).toBeEnabled())
    expect(screen.getByText(/a ring where it was estimated between detections/)).toBeVisible()
    fireEvent.click(trail)
    expect(trail).toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Generate annotated video' }))
    await waitFor(() => expect(posts()).toEqual(['/api/matches/1/jobs/video-export?ball_trail=true']))
  })

  it('summarises and downloads the current video', async () => {
    status = current
    panel()
    expect(await screen.findByText(/^Current annotated video · 0:36 · Generated/)).toBeVisible()
    const facts = screen.getByText('Resolution').closest('dl')!
    expect(within(facts).getByText('1280 × 720')).toBeVisible()
    expect(within(facts).getByText('H.264')).toBeVisible()
    expect(within(facts).getByText('3.0 MB')).toBeVisible()
    expect(within(facts).getByText('Named tracks').nextElementSibling).toHaveTextContent('4')
    expect(within(facts).getByText('Ball trail').nextElementSibling).toHaveTextContent('Off')
    expect(screen.queryByText(/does not play in most browsers/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Download annotated video' }))
    await waitFor(() => expect(downloads).toEqual(['footlytics-match-1-annotated.mp4']))
    expect(fetchMock).toHaveBeenCalledWith('/api/matches/1/video-export/file', expect.objectContaining({ headers: expect.objectContaining({ Accept: 'video/mp4' }) }))
  })

  it('keeps Management read-only while allowing the download', async () => {
    status = current
    panel({ canManage: false })
    expect(await screen.findByText(/^Current annotated video ·/)).toBeVisible()
    expect(screen.getByText(/Read-only\. Generating an annotated video requires/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Generate annotated video' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Download annotated video' })).toBeEnabled()
  })

  it('labels a stale or damaged video and disables its download', async () => {
    status = { ...current, current: false, stale: true }
    const view = panel()
    expect(await screen.findByText('The tracking result, team labels or player links have changed. Regenerate the annotated video to download it.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Download annotated video' })).toBeDisabled()
    view.unmount()
    status = { ...current, available: false, current: false, stale: true, summary: null }
    panel()
    expect(await screen.findByText('The saved annotated video is missing or damaged. Regenerate it.')).toBeVisible()
  })

  it('warns that the MPEG-4 fallback does not play in most browsers', async () => {
    status = { ...current, summary: { ...current.summary!, codec: 'mpeg4', ball_trail: true, ball_job_id: 9, ball_frames: 800 } }
    panel()
    expect(await screen.findByText('MPEG-4 Part 2')).toBeVisible()
    expect(screen.getByText(/does not play in most browsers/)).toBeVisible()
    expect(screen.getByText('Ball trail').nextElementSibling).toHaveTextContent('Experimental')
  })

  it('shows measured progress, blocks a second job and retries a failed one', async () => {
    jobs = [exportJob]
    const view = panel()
    expect(await screen.findByText('drawing video · 37%')).toBeVisible()
    expect(screen.getByRole('progressbar', { name: 'Annotated video progress' })).toHaveAttribute('value', '37')
    expect(screen.getByRole('button', { name: 'Generate annotated video' })).toBeDisabled()
    view.unmount()
    jobs = [{ ...exportJob, status: 'failed', current_stage: 'failed', error_message: 'The tracking result, team labels, player links or ball track changed after the export was queued. Retry to export the current results.' }]
    panel()
    expect(await screen.findByText(/changed after the export was queued/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Retry annotated video' }))
    await waitFor(() => expect(posts()).toEqual(['/api/jobs/41/retry']))
  })

  it('reports a refused download without saving anything', async () => {
    status = current
    fileResponse = () => json({ detail: 'The tracking result, team labels or player links have changed. Regenerate the annotated video to download it.' }, 409)
    panel()
    await screen.findByText(/^Current annotated video ·/)
    fireEvent.click(screen.getByRole('button', { name: 'Download annotated video' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Regenerate the annotated video/)
    expect(downloads).toEqual([])
  })
})
