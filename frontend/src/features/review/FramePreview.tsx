import { useEffect, useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronFirst, ChevronLast, ChevronLeft, ChevronRight, ImageOff, Keyboard, LoaderCircle, Maximize2, Minimize2, MousePointerClick } from 'lucide-react'
import { ErrorMessage, Field, QueryState } from '../football/ui'
import { loadOverlayFrame, loadReviewFrame, reviewKey } from './api'
import { BoxOverlay, FollowPanel, OverlayDetails } from './BoxOverlay'
import { frameAt, frameRange, isProcessedFrame, positionOf } from './frames'
import type { ReviewFrame, ReviewKind, ReviewSummary } from './types'

// Steps settle briefly so a scrub or key burst requests only its final frame:
// every backend preview scans the saved observations and decodes the video.
const SETTLE_MS = 200
const KEY_STEPS: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10 }

/** A frame shared with the other viewer: each new choice has a new version. */
export interface FrameSync { frame: number | null; version: number; onFrame: (frame: number) => void }

function PreviewImage({ frame, alt, actualSize, children }: { frame: ReviewFrame; alt: string; actualSize: boolean; children?: ReactNode }) {
  const image = useRef<HTMLImageElement>(null)
  const [error, setError] = useState<Error | null>(null)
  useEffect(() => {
    const url = URL.createObjectURL(frame.blob)
    if (image.current) image.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [frame.blob])
  const img = <img ref={image} alt={alt} hidden={error !== null}
    width={frame.width} height={frame.height} className={actualSize ? 'block max-w-none' : 'absolute inset-0 size-full object-contain'}
    onError={() => setError(new Error('The preview image could not be displayed. Load the frame again.'))}
    onLoad={(event) => {
      if (event.currentTarget.naturalWidth !== frame.width || event.currentTarget.naturalHeight !== frame.height) {
        setError(new Error('The preview image dimensions do not match. Refresh the review.'))
      }
    }} />
  return <>
    {/* Browser-drawn boxes share the image's box, so they stay aligned at either size. */}
    {children ? <div className={actualSize ? 'relative w-max' : 'absolute inset-0'}>{img}{error === null && children}</div> : img}
    {error && <div className="absolute inset-0 grid place-items-center p-4"><ErrorMessage error={error} /></div>}
  </>
}

/**
 * Saved-frame viewer for one result. Only a validated image for the frame the
 * user chose is shown; while another frame loads the stage shows its state.
 * The server draws the boxes by default; interactive mode draws the saved boxes
 * in the browser so they can be inspected and a track followed.
 */
export function FramePreview({ matchId, kind, summary, sync, onShown }: {
  matchId: number; kind: ReviewKind; summary: ReviewSummary; sync?: FrameSync; onShown?: (frame: number) => void
}) {
  const label = kind === 'detections' ? 'Player detection' : 'Player tracking'
  const range = frameRange(summary)
  const [selected, setSelected] = useState<number | null>(null)
  const [pending, setPending] = useState<number | null>(null)
  const [draft, setDraft] = useState<string | undefined>()
  const [validation, setValidation] = useState<Error | null>(null)
  const [actualSize, setActualSize] = useState(false)
  const [interactive, setInteractive] = useState(false)
  const [follow, setFollow] = useState<number | null>(null)
  const [hover, setHover] = useState<{ frame: number; index: number } | null>(null)
  const [syncVersion, setSyncVersion] = useState<number | undefined>(undefined)
  const timer = useRef<number | undefined>(undefined)
  const group = useRef<HTMLDivElement>(null)
  const scrubber = useRef<HTMLInputElement>(null)
  useEffect(() => () => window.clearTimeout(timer.current), [])
  // Without a frame number the backend returns the first frame with saved observations.
  const preview = useQuery({
    queryKey: [...reviewKey(matchId), kind, interactive ? 'overlay' : 'frame', summary.job_id, summary.job_updated_at, selected],
    queryFn: ({ signal }) => (interactive ? loadOverlayFrame : loadReviewFrame)(matchId, kind, summary, selected, signal),
    // One saved frame of one job version never changes, so focus does not reload it.
    retry: false, gcTime: 0, staleTime: Infinity, refetchOnWindowFocus: false,
  })
  // A reload of the same frame keeps it on screen; another frame starts without data.
  const shown = pending === null && preview.data && !preview.error ? preview.data : undefined
  const current = pending ?? selected ?? preview.data?.frameNumber ?? null
  // A frame chosen in the linked viewer replaces this one, and stays after unlinking.
  if (sync && sync.version !== syncVersion) {
    setSyncVersion(sync.version)
    if (sync.frame !== null && sync.frame !== current && range && isProcessedFrame(range, sync.frame)) {
      setSelected(sync.frame); setPending(null); setDraft(undefined); setValidation(null)
    }
  }
  const linkedVersion = sync?.version
  // A newer choice in the other viewer also cancels a step still settling here.
  useEffect(() => { window.clearTimeout(timer.current) }, [linkedVersion])
  const shownFrame = shown?.frameNumber
  useEffect(() => { if (shownFrame !== undefined) onShown?.(shownFrame) }, [shownFrame, onShown])
  const position = range && current !== null ? positionOf(range, current) : null
  const value = draft ?? (current === null ? '' : String(current))
  const waiting = pending !== null ? `Loading frame ${pending}…` : preview.isFetching
    ? selected === null ? 'Loading the first frame with saved observations…' : `Loading frame ${selected}…` : null
  const boxes = interactive && shown?.boxes ? shown.boxes : null
  const hovered = hover && shown && hover.frame === shown.frameNumber ? hover.index : null

  function request(frame: number, reload = false) {
    if (frame !== selected) setSelected(frame)
    else if (reload) void preview.refetch()
    sync?.onFrame(frame)
  }
  function go(index: number) {
    if (!range || position === null) return
    const frame = frameAt(range, index)
    if (frame === current) return
    // A focused First/Previous or Next/Last button is about to become disabled at
    // a boundary; move focus to the scrubber first so keyboard users stay in place.
    const edge = index <= 0 ? 'start' : index >= range.count - 1 ? 'end' : null
    const active = document.activeElement
    if (edge && active instanceof HTMLElement && active.dataset.edge === edge && group.current?.contains(active)) scrubber.current?.focus()
    setValidation(null); setDraft(undefined); setPending(frame)
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => { setPending(null); request(frame) }, SETTLE_MS)
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const number = Number(value)
    if (!range || !value.trim() || !isProcessedFrame(range, number)) {
      setValidation(new Error(`Choose a processed frame from ${summary.first_frame} to ${summary.last_frame}, in steps of ${summary.frame_stride}.`))
      return
    }
    window.clearTimeout(timer.current); setPending(null); setValidation(null); setDraft(undefined)
    request(number, true)
  }
  // Arrow, Page and Home/End keys step frames while a navigation button has focus.
  // Text and range inputs keep their own keys; modified keys stay with the browser.
  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!range || position === null || event.target instanceof HTMLInputElement || event.altKey || event.ctrlKey || event.metaKey) return
    const target = event.key === 'Home' ? 0 : event.key === 'End' ? range.count - 1
      : event.key in KEY_STEPS ? position + (KEY_STEPS[event.key] ?? 0) : null
    if (target === null) return
    event.preventDefault(); go(target)
  }

  const atStart = position === null || position <= 0
  const atEnd = position === null || !range || position >= range.count - 1
  const fill = range && position !== null && range.count > 1 ? (position / (range.count - 1)) * 100 : 0
  return <div className="mt-5">
    <figure className="min-w-0">
      <div className={`relative rounded-xl border border-line bg-black ${actualSize ? 'max-h-[75vh] overflow-auto' : 'overflow-hidden'}`}
        style={actualSize ? undefined : { aspectRatio: `${summary.frame_width} / ${summary.frame_height}` }}
        {...(actualSize ? { tabIndex: 0, role: 'region', 'aria-label': `${label} frame at full resolution` } : {})}>
        {shown && <PreviewImage key={preview.dataUpdatedAt} frame={shown} actualSize={actualSize} alt={boxes ? `${label} frame` : `${label} preview`}>
          {boxes && <BoxOverlay width={shown.width} height={shown.height} kind={kind} boxes={boxes} follow={follow} hovered={hovered}
            onHover={(index) => setHover(index === null ? null : { frame: shown.frameNumber, index })} onFollow={setFollow} />}
        </PreviewImage>}
        {!shown && <div className="absolute inset-0 grid place-items-center p-4 text-center text-sm text-slate-400">
          {waiting ? <p role="status" className="flex items-center gap-2"><LoaderCircle aria-hidden="true" className="size-4 animate-spin text-emerald-400 motion-reduce:animate-none" />{waiting}</p>
            : <p className="flex items-center gap-2"><ImageOff aria-hidden="true" className="size-4 text-slate-500" />Preview unavailable</p>}
        </div>}
      </div>
      <figcaption className="mt-2 flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
        {shown ? <p className="tabular-nums text-slate-300">Frame {shown.frameNumber} at {shown.timestamp.toFixed(3)} s · {shown.width} × {shown.height} pixels</p> : <span />}
        <div className="flex flex-wrap gap-2">
          <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs" aria-pressed={interactive} onClick={() => { setInteractive(!interactive); setHover(null) }}>
            <MousePointerClick aria-hidden="true" className="size-3.5" />Interactive boxes</button>
          <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs" aria-pressed={actualSize} onClick={() => setActualSize(!actualSize)}>
            {actualSize ? <Minimize2 aria-hidden="true" className="size-3.5" /> : <Maximize2 aria-hidden="true" className="size-3.5" />}{actualSize ? 'Fit to view' : 'Full resolution'}</button>
        </div>
      </figcaption>
      {shown && selected === null && <p className="text-xs text-slate-500">Opened at the first frame with saved observations.</p>}
      {interactive && <OverlayDetails kind={kind} boxes={boxes} hovered={hovered} follow={follow} onFollow={setFollow} />}
      {interactive && kind === 'tracking' && follow !== null && <FollowPanel matchId={matchId} summary={summary} trackId={follow} frame={current}
        seen={boxes ? boxes.find((box) => box.track_id === follow) : null} onStop={() => setFollow(null)}
        onJump={(frame) => { if (range) go(positionOf(range, frame)) }} />}
    </figure>
    {preview.error && <QueryState query={preview} />}
    {range ? <div ref={group} role="group" aria-label={`${label} frame navigation`} onKeyDown={keyDown} className="mt-3 rounded-xl border border-line bg-canvas/40 p-3">
      <div className="flex items-center gap-2">
        <button type="button" className="icon-button" data-edge="start" aria-label="First processed frame" disabled={atStart} onClick={() => go(0)}><ChevronFirst aria-hidden="true" className="size-4" /></button>
        <button type="button" className="button-secondary px-3" data-edge="start" disabled={atStart} onClick={() => go((position ?? 0) - 1)}>
          <ChevronLeft aria-hidden="true" className="size-4" /><span className="sr-only lg:not-sr-only">Previous frame</span></button>
        <input ref={scrubber} type="range" className="frame-scrubber min-w-0 flex-1" min={0} max={range.count - 1} step={1} value={position ?? 0} disabled={position === null || range.count === 1}
          style={{ '--fill': `${fill}%` } as CSSProperties} aria-label={`${label} frame position`}
          aria-valuetext={current === null ? undefined : `Frame ${current}, processed frame ${(position ?? 0) + 1} of ${range.count}`}
          onChange={(event) => go(Number(event.target.value))} />
        <button type="button" className="button-secondary px-3" data-edge="end" disabled={atEnd} onClick={() => go((position ?? 0) + 1)}>
          <span className="sr-only lg:not-sr-only">Next frame</span><ChevronRight aria-hidden="true" className="size-4" /></button>
        <button type="button" className="icon-button" data-edge="end" aria-label="Last processed frame" disabled={atEnd} onClick={() => go(range.count - 1)}><ChevronLast aria-hidden="true" className="size-4" /></button>
      </div>
      <div className="mt-2 flex items-center justify-between gap-3 px-1 text-xs tabular-nums text-slate-500">
        <span>{`Frame ${range.first}`}</span>
        <span className="text-slate-300">{position === null ? 'Locating first frame…' : `Processed frame ${position + 1} of ${range.count}`}</span>
        <span>{`Frame ${range.last}`}</span>
      </div>
      <div className="mt-3 flex flex-wrap items-end justify-between gap-3 border-t border-line pt-3">
        <form aria-label={`Load ${kind} preview`} onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <Field label="Processed frame"><input className="field-input w-32 py-2" type="number" required min={range.first} max={range.last} step={range.stride}
            value={value} onChange={(event) => setDraft(event.target.value)} /></Field>
          <button className="button-primary" disabled={preview.isFetching && pending === null && selected === Number(value)}>Load frame</button>
        </form>
        <p className="hidden items-center gap-2 text-xs text-slate-500 md:flex"><Keyboard aria-hidden="true" className="size-4" />
          {`With a frame button focused: ← → step, PgUp/PgDn ±10, Home/End first/last. Sampled every ${range.stride === 1 ? 'frame' : `${range.stride} frames`}.`}</p>
      </div>
      <ErrorMessage error={validation} />
    </div> : <ErrorMessage error={new Error('The saved frame range is inconsistent. Refresh the review.')} />}
  </div>
}
