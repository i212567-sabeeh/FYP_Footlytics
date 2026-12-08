import { FootballPitch } from '../../components/FootballPitch'
import { duration, metric } from './format'
import type { PathInterval } from './types'

const MOVING = 'rgb(110 231 183 / 0.8)'
const SPRINTING = 'rgb(251 113 133 / 0.95)'

/** The fields a track path and a linked player's combined path share. */
export interface PathData {
  pitch_length_metres: number
  pitch_width_metres: number
  sprint_speed_threshold_mps: number
  measured_interval_count: number
  total_distance_metres: number
  active_duration_seconds: number
  intervals: PathInterval[]
}

function Swatch({ color, wide = false }: { color: string; wide?: boolean }) {
  return <span aria-hidden="true" className={`inline-block w-6 shrink-0 rounded-full ${wide ? 'h-1' : 'h-0.5'}`} style={{ backgroundColor: color }} />
}

/**
 * Measured movement drawn on the pitch: one line per valid movement interval,
 * exactly the windows that make up the distance. Unmeasured periods stay blank.
 */
export function PathView({ data, subject }: { data: PathData; subject: string }) {
  const { intervals } = data
  if (!intervals.length) {
    return <p className="analytics-state" role="status">No measured movement is available for {subject}. Its observations never formed a valid movement interval.</p>
  }
  const line = Math.min(data.pitch_length_metres, data.pitch_width_metres) / 260
  const first = intervals[0]!, last = intervals[intervals.length - 1]!
  const sprints = intervals.filter((interval) => interval.above_sprint_threshold).length
  const simplified = intervals.some((interval) => interval.merged_intervals > 1)
  return <figure className="mt-6 min-w-0 max-w-5xl">
    <p className="mb-2 flex flex-wrap justify-between gap-x-4 gap-y-1 text-xs text-slate-400"><span>X → pitch length · Y ↓ pitch width · Origin (0, 0) at top-left</span>
      <span className="tabular-nums">{`${data.measured_interval_count.toLocaleString('en-GB')} measured intervals`}</span></p>
    <div className="overflow-hidden rounded-xl border border-line">
      <FootballPitch muted length={data.pitch_length_metres} width={data.pitch_width_metres}
        label={`${subject} measured movement path, ${data.pitch_length_metres} by ${data.pitch_width_metres} metres`}
        overlay={<g aria-label="Measured movement" strokeLinecap="round">
          {intervals.map((interval, index) => <line key={index} data-track-id={interval.track_id} data-sprint={interval.above_sprint_threshold ? 'true' : 'false'}
            x1={interval.start_x} y1={interval.start_y} x2={interval.end_x} y2={interval.end_y}
            stroke={interval.above_sprint_threshold ? SPRINTING : MOVING} strokeWidth={line * (interval.above_sprint_threshold ? 2.2 : 1.3)} />)}
          <circle data-marker="start" cx={first.start_x} cy={first.start_y} r={line * 4} fill="rgb(236 253 245)" stroke="rgb(2 6 23)" strokeWidth={line}>
            <title>{`First measured position at ${duration(first.start_timestamp)}`}</title></circle>
          <rect data-marker="end" x={last.end_x - line * 3.5} y={last.end_y - line * 3.5} width={line * 7} height={line * 7} fill="rgb(2 6 23)" stroke="rgb(236 253 245)" strokeWidth={line}>
            <title>{`Last measured position at ${duration(last.end_timestamp)}`}</title></rect>
        </g>} />
    </div>
    <figcaption className="mt-5 grid gap-5 text-sm text-slate-400 lg:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]">
      <div className="min-w-0 space-y-3">
        <ul className="flex flex-wrap gap-x-5 gap-y-2 text-xs" aria-label="Path legend">
          <li className="flex items-center gap-2"><Swatch color={MOVING} />Measured movement</li>
          <li className="flex items-center gap-2"><Swatch color={SPRINTING} wide />{`At or above sprint speed (${metric(data.sprint_speed_threshold_mps * 3.6, 'km/h')})`}</li>
          <li className="flex items-center gap-2"><span aria-hidden="true" className="size-3 rounded-full border border-slate-900 bg-emerald-50" />{`Start ${duration(first.start_timestamp)}`}</li>
          <li className="flex items-center gap-2"><span aria-hidden="true" className="size-3 border border-emerald-50 bg-slate-950" />{`End ${duration(last.end_timestamp)}`}</li>
        </ul>
        <p className="text-xs leading-5">Lines join consecutive measured positions only. Gaps between observations, rejected positions and excluded intervals stay blank; nothing is interpolated.
          {simplified && ' This long path is drawn from connected windows joined for display; distance and timing are unchanged.'}</p>
      </div>
      <dl className="grid min-w-0 grid-cols-2 gap-3 rounded-xl border border-line bg-canvas/40 p-4">
        <div><dt className="text-xs text-slate-400">Measured distance</dt><dd className="mt-1 font-semibold tabular-nums text-slate-100">{metric(data.total_distance_metres, 'm')}</dd></div>
        <div><dt className="text-xs text-slate-400">Measured time</dt><dd className="mt-1 font-semibold tabular-nums text-slate-100">{duration(data.active_duration_seconds)}</dd></div>
        <div><dt className="text-xs text-slate-400">Sprint-speed windows</dt><dd className="mt-1 font-semibold tabular-nums text-slate-100">{sprints.toLocaleString('en-GB')}</dd></div>
        <div><dt className="text-xs text-slate-400">Lines drawn</dt><dd className="mt-1 font-semibold tabular-nums text-slate-100">{intervals.length.toLocaleString('en-GB')}</dd></div>
      </dl>
    </figcaption>
  </figure>
}
