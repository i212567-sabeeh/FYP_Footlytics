import { useState, type FormEvent } from 'react'
import { ChevronFirst, ChevronLast, LoaderCircle, LocateFixed, SkipBack, SkipForward, X, type LucideIcon } from 'lucide-react'
import { TEAM_LABELS } from '../analytics/types'
import { ErrorMessage, Field } from '../football/ui'
import { useTrackAppearances } from './api'
import { nextAppearance, previousAppearance } from './frames'
import type { ReviewBox, ReviewKind, ReviewSummary } from './types'

const percent = (value: number) => `${Math.round(value * 100)}%`
// The same labels the server draws on the preview (app/cv/preview.py), plus a linked name.
const boxLabel = (box: ReviewBox) => box.track_id === null ? `person ${percent(box.confidence)}`
  : box.player_name ? `${box.track_id} · ${box.player_name}` : `ID ${box.track_id}`
const trackName = (box: ReviewBox) => [`Track ${box.track_id}`, box.player_name].filter(Boolean).join(' · ')
function describeBox(box: ReviewBox): string {
  const parts = box.track_id === null ? ['Person detection'] : [trackName(box), box.team && TEAM_LABELS[box.team]]
  return [...parts, `confidence ${percent(box.confidence)}`].filter(Boolean).join(' · ')
}

/**
 * Saved boxes drawn by the browser over the undrawn frame, in frame pixels. One
 * colour for every box, as on the server preview; only a followed track stands out.
 */
export function BoxOverlay({ width, height, kind, boxes, follow, hovered, onHover, onFollow }: {
  width: number; height: number; kind: ReviewKind; boxes: ReviewBox[]; follow: number | null
  hovered: number | null; onHover: (index: number | null) => void; onFollow: (trackId: number | null) => void
}) {
  // Label height in frame pixels: readable when a full-HD frame is fitted to the panel.
  const size = Math.max(10, width / 90)
  return <svg className="absolute inset-0 size-full" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="xMidYMid meet" role="group"
    aria-label={`${boxes.length} saved ${kind === 'detections' ? 'detection' : 'tracking'} ${boxes.length === 1 ? 'box' : 'boxes'}`}
    onMouseLeave={() => onHover(null)}>
    {boxes.map((box, index) => {
      const followed = follow !== null && box.track_id === follow
      const trackId = box.track_id
      return <g key={index} data-track-id={trackId ?? undefined} data-followed={followed || undefined} opacity={follow !== null && !followed ? 0.4 : 1}
        className={trackId !== null ? 'cursor-pointer' : undefined} onMouseEnter={() => onHover(index)}
        onClick={trackId === null ? undefined : () => onFollow(followed ? null : trackId)}>
        <title>{describeBox(box)}</title>
        <rect x={box.x1} y={box.y1} width={box.x2 - box.x1} height={box.y2 - box.y1} vectorEffect="non-scaling-stroke" pointerEvents="all"
          fill={hovered === index ? 'rgb(52 211 153 / 0.18)' : 'transparent'} stroke={followed ? '#fbbf24' : '#34d399'}
          strokeWidth={followed || hovered === index ? 3 : 1.5} />
        <text x={box.x1} y={Math.max(size, box.y1 - size * 0.35)} fontSize={size} fontWeight={600} fill={followed ? '#fde68a' : '#d1fae5'}
          stroke="rgb(2 6 23 / 0.85)" strokeWidth={size / 5} paintOrder="stroke">{boxLabel(box)}</text>
      </g>
    })}
  </svg>
}

/** What the pointer is over, the tracks in this frame and a track to follow by ID. */
export function OverlayDetails({ kind, boxes, hovered, follow, onFollow }: {
  kind: ReviewKind; boxes: ReviewBox[] | null; hovered: number | null; follow: number | null; onFollow: (trackId: number | null) => void
}) {
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<Error | null>(null)
  const box = hovered === null ? undefined : boxes?.[hovered]
  const tracks = boxes?.filter((item) => item.track_id !== null) ?? []
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const id = Number(draft)
    if (!draft.trim() || !Number.isSafeInteger(id) || id < 1) { setError(new Error('Enter a positive whole track ID.')); return }
    setError(null); onFollow(id)
  }
  return <div className="mt-2 space-y-3 text-sm">
    <p className="min-h-5 text-xs text-slate-400" aria-live="polite">{box ? `Hovered box: ${describeBox(box)}`
      : kind === 'tracking' ? 'Hover a box for its details. Select a box or a track below to follow it.' : 'Hover a box for its details.'}</p>
    {kind === 'tracking' && <div className="flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <p className="text-xs text-slate-500">{boxes === null ? 'Loading tracks…' : tracks.length ? 'Tracks in this frame' : 'No tracks in this frame'}</p>
        {tracks.length > 0 && <div className="mt-1 flex flex-wrap gap-1.5">{tracks.map((item, index) => <button key={`${item.track_id}:${index}`} type="button"
          aria-pressed={item.track_id === follow} onClick={() => onFollow(item.track_id === follow ? null : item.track_id)}
          className={`rounded-full border px-2.5 py-1 text-xs font-medium ${item.track_id === follow
            ? 'border-amber-300/50 bg-amber-300/15 text-amber-100' : 'border-line-strong text-slate-300 hover:border-emerald-400/40 hover:text-emerald-100'}`}>
          {trackName(item)}</button>)}</div>}
      </div>
      <form className="flex items-end gap-2" aria-label="Follow a track by ID" onSubmit={submit}>
        <Field label="Follow track ID"><input className="field-input w-28 py-1.5" inputMode="numeric" value={draft} onChange={(event) => setDraft(event.target.value)} /></Field>
        <button className="button-secondary min-h-9 px-3 py-1.5" type="submit">Follow</button>
      </form>
    </div>}
    <ErrorMessage error={error} />
  </div>
}

/** Where a followed track appears in the saved tracking result, with jumps between its runs. */
export function FollowPanel({ matchId, summary, trackId, frame, seen, onJump, onStop }: {
  matchId: number; summary: ReviewSummary; trackId: number; frame: number | null
  /** The track's box in the shown frame; undefined when absent, null while a frame loads. */
  seen: ReviewBox | undefined | null; onJump: (frame: number) => void; onStop: () => void
}) {
  const query = useTrackAppearances(matchId, summary, trackId)
  const data = query.data
  const runs = data?.segments.length ?? 0
  // The shown box names the track at once; the whole-result lookup confirms it.
  const name = data ? data.player_name : seen?.player_name
  const team = data ? data.team : seen?.team
  const jump = (label: string, target: number | null, Icon: LucideIcon) => <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs"
    disabled={target === null || target === frame} onClick={() => { if (target !== null) onJump(target) }}>
    <Icon aria-hidden="true" className="size-3.5" />{label}</button>
  return <div role="group" aria-label={`Follow Track ${trackId}`} className="mt-3 rounded-xl border border-amber-300/30 bg-amber-300/5 p-3 text-sm">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="flex min-w-0 items-center gap-2 font-medium text-amber-100"><LocateFixed aria-hidden="true" className="size-4 shrink-0" />
        {[`Following Track ${trackId}`, name, team && TEAM_LABELS[team]].filter(Boolean).join(' · ')}</p>
      <button type="button" className="button-secondary min-h-8 px-3 py-1 text-xs" onClick={onStop}><X aria-hidden="true" className="size-3.5" />Stop following</button>
    </div>
    {seen !== null && <p className="mt-1 text-slate-300">{seen ? `Track ${trackId} is in this frame.` : `Track ${trackId} is not in this frame.`}</p>}
    {query.isPending && <p role="status" className="mt-1 flex items-center gap-2 text-xs text-slate-400">
      <LoaderCircle aria-hidden="true" className="size-3.5 animate-spin motion-reduce:animate-none" />{`Finding where Track ${trackId} appears…`}</p>}
    <ErrorMessage error={query.error} />
    {data && <>
      <p className="mt-1 text-xs text-slate-400">{`Seen in ${data.observations} processed frames from frame ${data.first_frame} to ${data.last_frame}, in ${runs} ${runs === 1 ? 'run' : 'runs'}.`}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        {jump('First appearance', data.first_frame, ChevronFirst)}
        {jump('Previous appearance', frame === null ? null : previousAppearance(data.segments, frame), SkipBack)}
        {jump('Next appearance', frame === null ? null : nextAppearance(data.segments, frame), SkipForward)}
        {jump('Last appearance', data.last_frame, ChevronLast)}
      </div>
      <p className="mt-2 text-xs leading-5 text-slate-500">A run is a stretch of consecutive processed frames that show the track; the frame controls step within one. A track ID is not a player identity and can switch between people.</p>
    </>}
  </div>
}
