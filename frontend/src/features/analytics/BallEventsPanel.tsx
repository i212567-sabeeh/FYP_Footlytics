import { useState } from 'react'
import { ArrowRightLeft, CircleDot, FlaskConical, ListFilter, Lock, TriangleAlert, Workflow } from 'lucide-react'
import { Field, Pager } from '../football/ui'
import { UPLOAD_PENDING, useVideoUploading } from '../media/api'
import { isActiveJob, type ProcessingJob } from '../media/types'
import { JobCard, OtherActiveJobs } from './AnalyticsJobs'
import { useBallResult, useEventItems, useJobAction, useMatchEvents } from './api'
import { metric } from './format'
import { availabilityOf, TEAM_TONES, type Availability } from './results'
import { Metric, MetricRow, Note, ResultState } from './ResultState'
import { TEAM_LABELS, type BallResult, type EventsResult, type EventSummary, type MatchEvent, type MatchEventType, type TacticalTeam, type TeamEvents } from './types'

type ExperimentalJob = 'ball_tracking' | 'match_events'
const OWN_JOBS: readonly ExperimentalJob[] = ['ball_tracking', 'match_events']
const EVENT_LABELS: Record<MatchEventType, [one: string, many: string]> = {
  pass: ['Pass', 'passes'], turnover: ['Turnover', 'turnovers'], shot: ['Shot candidate', 'shot candidates'],
}

const count = (value: number) => value.toLocaleString('en-GB')
const percent = (share: number | null) => metric(share === null ? null : share * 100, '%')
const seconds = (value: number) => metric(value, 's')
/** Match clock to a tenth of a second, e.g. 1:05.4. */
function clock(value: number) {
  const tenths = Math.round(value * 10)
  return `${Math.floor(tenths / 600)}:${((tenths % 600) / 10).toFixed(1).padStart(4, '0')}`
}
function listed(items: string[]) {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`
}
const notApplicable = <><span aria-hidden="true">—</span><span className="sr-only">Not applicable</span></>

function Chips({ items }: { items: string[] }) {
  return <ul className="mt-4 flex flex-wrap gap-2 text-xs text-slate-300">
    {items.map((item) => <li key={item} className="rounded-full border border-line-strong px-2.5 py-1">{item}</li>)}
  </ul>
}

function TeamChip({ team }: { team: TacticalTeam }) {
  return <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${TEAM_TONES[team].badge}`}>
    <span aria-hidden="true" className={`size-1.5 rounded-full ${TEAM_TONES[team].dot}`} />{TEAM_LABELS[team]}</span>
}

function ExperimentalNotice() {
  return <section className="panel min-w-0" aria-labelledby="ball-events-heading">
    <h2 id="ball-events-heading" className="flex items-center gap-2 text-xl font-semibold"><FlaskConical aria-hidden="true" className="size-5 text-amber-300" />Ball and events (experimental)</h2>
    <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">The ball is found by a general-purpose object detector, not one trained for football footage.
      In held-out tests it located about two thirds of the balls in broadcast clips but only about one in five in a wide panoramic view.
      A ball in the air is placed on the pitch as if it were on the ground.</p>
    <Note icon={TriangleAlert} tone="amber">Possession, passes, turnovers and shot candidates are inferred from this partial ball track and the cleaned player positions by simple rules.
      They have not been checked against recorded match events: treat them as indications, not statistics.</Note>
  </section>
}

function BallView({ data }: { data: BallResult }) {
  const { summary } = data
  const located = summary.detected_frames + summary.interpolated_frames
  return <>
    <Chips items={[`Result #${data.job_id}`, `${summary.model} at ${summary.inference_image_size} px`,
      summary.frame_stride === 1 ? 'Every frame' : `Every ${summary.frame_stride} frames`,
      summary.tiles_per_frame > 1 ? `${summary.tiles_per_frame} tiles per frame` : 'Whole frame', 'Ball assumed on the ground']} />
    <dl className="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-3">
      <Metric label="Ball located" value={percent(summary.coverage)} hint={`${count(located)} of ${count(summary.processed_frames)} sampled frames.`} />
      <Metric label="Detected" value={count(summary.detected_frames)} hint="Sampled frames in which the detector found the ball." />
      <Metric label="Interpolated" value={count(summary.interpolated_frames)} hint="Short gaps filled between detections." />
      <Metric label="Not located" value={count(summary.missing_frames)} hint="Sampled frames without a ball position." />
      <Metric label="Track segments" value={count(summary.segments)} hint="Continuous stretches of the ball track." />
      <Metric label="On the pitch" value={count(summary.inside_frames)}
        hint={`Inside the lines or within ${metric(summary.boundary_tolerance_metres, 'm')} of them, of ${count(summary.mapped_frames)} positions mapped to the pitch.`} />
    </dl>
    {summary.timestamp_fallback_frames > 0 && <Note icon={TriangleAlert} tone="amber">
      {count(summary.timestamp_fallback_frames)} sampled frames had no usable video timestamp; their times were estimated from the frame rate.</Note>}
    {summary.stationary_candidates ? <Note icon={ListFilter}>
      {count(summary.stationary_candidates)} ball candidates were left out where something stayed in one place
      for {metric(summary.stationary_seconds, 's', 0)} or longer, such as a spare ball or a marker.</Note> : null}
  </>
}

function PossessionBar({ teams }: { teams: TeamEvents[] }) {
  const shown = teams.filter((team) => (team.possession_share ?? 0) > 0)
  if (!shown.length) return <p className="mt-3 text-sm text-slate-400">No possession time could be attributed to either team.</p>
  return <div className="mt-3">
    <div aria-hidden="true" className="flex h-3 overflow-hidden rounded-full bg-slate-800">
      {shown.map((team) => <span key={team.team} className={TEAM_TONES[team.team].bar} style={{ width: `${(team.possession_share ?? 0) * 100}%` }} />)}
    </div>
    <p className="mt-2 flex flex-wrap justify-between gap-2 text-sm font-medium">
      {teams.map((team) => <span key={team.team} className={TEAM_TONES[team.team].text}>{TEAM_LABELS[team.team]} {percent(team.possession_share)}</span>)}</p>
  </div>
}

const TEAM_ROWS: readonly [label: string, value: (team: TeamEvents) => string][] = [
  ['Possession share', (team) => percent(team.possession_share)],
  ['Possession time', (team) => seconds(team.possession_seconds)],
  ['Time on the ball', (team) => seconds(team.control_seconds)],
  ['Possession spells', (team) => count(team.spells)],
  ['Passes', (team) => count(team.passes)],
  ['Turnovers lost', (team) => count(team.turnovers_lost)],
  ['Turnovers won', (team) => count(team.turnovers_won)],
  ['Shot candidates', (team) => count(team.shots)],
]

// Three narrow columns: tighter cells and wrapping labels keep it unscrolled on phones.
const CELL = 'px-2 sm:px-4'

function TeamTable({ teams }: { teams: TeamEvents[] }) {
  return <div className="analytics-scroll mt-4" tabIndex={0} role="region" aria-label="Team event comparison"><table className="analytics-table">
    <caption className="sr-only">Experimental possession and event counts by team</caption>
    <thead><tr><th scope="col" className={CELL}>Measure</th>
      {teams.map((team) => <th key={team.team} scope="col" className={`${CELL} text-right`}>{TEAM_LABELS[team.team]}</th>)}</tr></thead>
    <tbody>{TEAM_ROWS.map(([label, value]) => <tr key={label}><th scope="row" className={`${CELL} whitespace-normal`}>{label}</th>
      {teams.map((team) => <td key={team.team} className={`${CELL} text-right`}>{value(team)}</td>)}</tr>)}</tbody>
  </table></div>
}

type FrameState = 'controlled_frames' | 'contested_frames' | 'loose_frames' | 'unattributed_frames' | 'unsynced_frames' | 'out_of_play_frames' | 'no_ball_frames'
const FRAME_STATES: readonly [FrameState, string, string][] = [
  ['controlled_frames', 'Controlled', 'One player within the control radius and clearly the closest.'],
  ['contested_frames', 'Contested', 'Players of both teams about equally close to the ball.'],
  ['loose_frames', 'Loose', 'No player within the control radius.'],
  ['unattributed_frames', 'Unattributed', 'The closest player has no team assignment.'],
  ['unsynced_frames', 'No player positions', 'No cleaned player positions close enough in time.'],
  ['out_of_play_frames', 'Out of play', 'The ball was beyond the lines.'],
  ['no_ball_frames', 'No ball', 'The ball was not located on the pitch plane.'],
]

function FrameStates({ summary }: { summary: EventSummary }) {
  return <dl className="mt-1 divide-y divide-line">
    {FRAME_STATES.map(([key, label, hint]) => <MetricRow key={key} label={label} hint={hint}
      value={`${count(summary[key])} · ${percent(summary.analysed_frames ? summary[key] / summary.analysed_frames : null)}`} />)}
  </dl>
}

function EventRow({ event }: { event: MatchEvent }) {
  const [label] = EVENT_LABELS[event.event_type]
  return <tr>
    <th scope="row" className="tabular-nums">{clock(event.start_seconds)}</th>
    <td>{label}</td>
    <td><TeamChip team={event.team} /></td>
    <td>Track {event.from_track_id}</td>
    <td>{event.to_track_id === null ? notApplicable : <span className="inline-flex flex-wrap items-center gap-2">Track {event.to_track_id}
      {event.to_team && event.to_team !== event.team && <TeamChip team={event.to_team} />}</span>}</td>
    <td className="text-right tabular-nums">{metric(event.distance_metres, 'm')}</td>
    <td className="text-right tabular-nums">{percent(event.ball_observed_share)}</td>
    <td className="tabular-nums">{event.event_type === 'shot'
      ? `${metric(event.ball_speed_mps, 'm/s')}, ${metric(event.goal_distance_metres, 'm')} from goal` : notApplicable}</td>
  </tr>
}

function EventList({ matchId, version, jobId }: { matchId: number; version: string; jobId: number }) {
  const [type, setType] = useState<MatchEventType | ''>('')
  const [offset, setOffset] = useState(0)
  const items = useEventItems(matchId, version, jobId, type, offset)
  return <div className="mt-6 border-t border-line pt-5">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <h3 className="flex items-center gap-2 text-lg font-semibold"><ListFilter aria-hidden="true" className="size-5 text-emerald-300" />Inferred events</h3>
      <Field label="Event type"><select className="field-input" value={type} onChange={(event) => { setType(event.target.value as MatchEventType | ''); setOffset(0) }}>
        <option value="">All events</option><option value="pass">Passes</option><option value="turnover">Turnovers</option><option value="shot">Shot candidates</option>
      </select></Field>
    </div>
    <ResultState query={items} name="Inferred events">{items.data && (items.data.total === 0
      ? <p className="analytics-state mt-4">No {type ? EVENT_LABELS[type][1] : 'events'} were inferred in this result.</p>
      : <>
        <div className="analytics-scroll mt-4" tabIndex={0} role="region" aria-label="Inferred events table"><table className="analytics-table">
          <caption className="sr-only">Experimental inferred events in time order</caption>
          <thead><tr>{['Time', 'Event', 'Team', 'From', 'To', 'Ball travel', 'Ball seen', 'Shot'].map((label, index) =>
            <th key={label} scope="col" className={index === 5 || index === 6 ? 'text-right' : undefined}>{label}</th>)}</tr></thead>
          <tbody>{items.data.items.map((event) => <EventRow key={event.event_id} event={event} />)}</tbody>
        </table></div>
        <Pager total={items.data.total} offset={offset} onChange={setOffset} />
      </>)}</ResultState>
  </div>
}

function EventsView({ matchId, version, data }: { matchId: number; version: string; data: EventsResult }) {
  const { summary } = data
  return <>
    <Chips items={[`Result #${data.job_id}`, `Ball result #${summary.ball_job_id}`, `Control within ${metric(summary.control_radius_metres, 'm')}`,
      `Passes of ${metric(summary.min_pass_distance_metres, 'm')} or more`, `Shots from ${metric(summary.shot_min_speed_mps, 'm/s')}`]} />
    <dl className="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-3 xl:grid-cols-5">
      <Metric label="Possession coverage" value={percent(summary.possession_coverage)}
        hint={`${seconds(summary.attributed_seconds)} of ${seconds(summary.analysed_seconds)} attributed to a team.`} />
      <Metric label="Possession spells" value={count(summary.spells)} hint="Runs of control by one player." />
      <Metric label="Passes" value={count(summary.passes)} hint="Control moved to a teammate." />
      <Metric label="Turnovers" value={count(summary.turnovers)} hint="Control moved to an opponent." />
      <Metric label="Shot candidates" value={count(summary.shots)} hint="Fast ball movement towards a goal mouth." />
    </dl>
    <div className="mt-6 grid gap-6 xl:grid-cols-2">
      <div className="min-w-0">
        <h3 className="text-lg font-semibold">Possession by team</h3>
        <PossessionBar teams={data.teams} />
        <TeamTable teams={data.teams} />
      </div>
      <div className="min-w-0">
        <h3 className="text-lg font-semibold">Ball control in sampled frames</h3>
        <FrameStates summary={summary} />
      </div>
    </div>
    {/* A new publication starts again from its first page, unfiltered. */}
    <EventList key={data.job_id} matchId={matchId} version={version} jobId={data.job_id} />
  </>
}

function BallEventsJobs({ matchId, jobs, canManage, ballReady, trajectoriesReady, assignmentsReady, outputs }: {
  matchId: number; jobs: ProcessingJob[]; canManage: boolean; ballReady: boolean; trajectoriesReady: boolean; assignmentsReady: boolean
  outputs: Record<ExperimentalJob, Availability>
}) {
  const active = jobs.some(isActiveJob)
  const uploading = useVideoUploading(matchId)
  const { action, error } = useJobAction<ExperimentalJob>(matchId)
  const missing = ([[ballReady, 'a current ball track'], [trajectoriesReady, 'current cleaned trajectories'], [assignmentsReady, 'current team assignments']] as const)
    .filter(([ready]) => !ready).map(([, item]) => item)
  const busy = action.isPending || active || uploading
  const card = (type: ExperimentalJob) => ({ type, matchId, canManage, latest: jobs.find((job) => job.job_type === type), output: outputs[type],
    pending: action.isPending && action.variables.type === type, onStart: () => action.mutate({ type }), onRetry: (retryId: number) => action.mutate({ type, retryId }) })
  return <section className="panel" aria-labelledby="ball-processing-heading">
    <h2 id="ball-processing-heading" className="flex items-center gap-2 text-xl font-semibold"><Workflow aria-hidden="true" className="size-5 text-emerald-300" />Experimental processing</h2>
    <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-400">Ball tracking reads the source video and needs its saved pitch calibration. Match events combine the current ball track
      with the cleaned trajectories and team assignments. Both run in the background; visiting this tab never starts a job.</p>
    {missing.length > 0 && <Note icon={TriangleAlert} tone="amber">Match events need {listed(missing)}.</Note>}
    {!canManage && <Note icon={Lock}>Read-only results. Running these jobs requires an editable match and an Admin, Coach or Analyst role.</Note>}
    {canManage && uploading && <Note icon={TriangleAlert} tone="amber">{UPLOAD_PENDING}</Note>}
    {error && <p className="mt-3 break-words text-sm text-red-300" role="alert">{error}</p>}
    <OtherActiveJobs jobs={jobs} own={OWN_JOBS} matchId={matchId} canManage={canManage} />
    <div className="mt-5 grid gap-4 md:grid-cols-2">
      <JobCard {...card('ball_tracking')} icon={CircleDot} disabled={busy} startLabel="Track the Ball" />
      <JobCard {...card('match_events')} icon={ArrowRightLeft} disabled={busy || missing.length > 0} startLabel="Infer Match Events" />
    </div>
  </section>
}

/** Experimental Phase 16/17 results. Its queries run only while this tab is open. */
export function BallEventsPanel({ matchId, jobs, canManage, trajectoriesReady, assignmentsReady, ballVersion, eventsVersion }: {
  matchId: number; jobs: ProcessingJob[]; canManage: boolean; trajectoriesReady: boolean; assignmentsReady: boolean; ballVersion: string; eventsVersion: string
}) {
  const ball = useBallResult(matchId, ballVersion)
  const events = useMatchEvents(matchId, eventsVersion)
  return <>
    <ExperimentalNotice />
    <section className="panel min-w-0" aria-labelledby="ball-track-heading">
      <h2 id="ball-track-heading" className="flex items-center gap-2 text-xl font-semibold"><CircleDot aria-hidden="true" className="size-5 text-emerald-300" />Ball track</h2>
      <ResultState query={ball} name="Ball tracking results">{ball.data && <BallView data={ball.data} />}</ResultState>
    </section>
    <section className="panel min-w-0" aria-labelledby="events-heading">
      <h2 id="events-heading" className="flex items-center gap-2 text-xl font-semibold"><ArrowRightLeft aria-hidden="true" className="size-5 text-emerald-300" />Possession and events</h2>
      <ResultState query={events} name="Match events">{events.data && <EventsView matchId={matchId} version={eventsVersion} data={events.data} />}</ResultState>
    </section>
    <BallEventsJobs matchId={matchId} jobs={jobs} canManage={canManage} ballReady={ball.isSuccess && !ball.isFetching}
      trajectoriesReady={trajectoriesReady} assignmentsReady={assignmentsReady}
      outputs={{ ball_tracking: availabilityOf(ball), match_events: availabilityOf(events) }} />
  </>
}
