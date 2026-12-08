import { useRef, type ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { Activity, ArrowDownWideNarrow, ArrowUpNarrowWide, Flame, Footprints, ListChecks, MousePointerClick, Route, TriangleAlert, Zap, type LucideIcon } from 'lucide-react'
import type { Page } from '../football/types'
import { Field, Pager } from '../football/ui'
import { CoverageSummary, LinkedName, type TrackView } from './HeatmapPanel'
import { usePlayerDetail, useTrackCoverage } from './api'
import { duration, metric, movement, peakBasis, speedBasis, sprintText } from './format'
import { Metric, ResultState, TeamBadge } from './ResultState'
import type { PlayerAnalytics, TeamAssignment } from './types'

export type SortKey = 'track_id' | 'active_duration_seconds' | 'total_distance_metres' | 'average_speed_kmh' | 'peak_speed_kmh' | 'sprint_count'
export interface PlayerSort { key: SortKey; descending: boolean }
function sortPlayers(rows: PlayerAnalytics[], { key, descending }: PlayerSort): PlayerAnalytics[] {
  return [...rows].sort((a, b) => {
    const first = a[key] ?? null, second = b[key] ?? null
    if (first === null) return second === null ? a.track_id - b.track_id : 1
    if (second === null) return -1
    return (descending ? second - first : first - second) || a.track_id - b.track_id
  })
}
const COLUMNS = ['Track', 'Team', 'Observed', 'Distance', 'Average speed', 'Peak speed', 'Sprints', 'Sprint distance'] as const

/** Tracks are fragments: say how much of the video they actually cover. */
function CoverageBanner({ matchId, version }: { matchId: number; version: string }) {
  const coverage = useTrackCoverage(matchId, version).data
  if (!coverage) return null
  return <div role="note" aria-label="Track coverage" className="mt-4 rounded-xl border border-amber-400/30 bg-amber-400/5 p-4 text-sm leading-6 text-amber-100">
    <p className="flex items-start gap-2"><TriangleAlert aria-hidden="true" className="mt-1 size-4 shrink-0" />{coverage.warning}</p>
    <p className="mt-1 text-xs text-amber-200/80">{[
      `${coverage.track_count.toLocaleString('en-GB')} CV tracks`,
      `median observed ${metric(coverage.median_observed_seconds, 's')}`,
      `longest ${metric(coverage.longest_observed_seconds, 's')}`,
      coverage.mean_simultaneous_tracks !== null ? `${metric(coverage.mean_simultaneous_tracks)} tracks measured at once on average` : null,
      coverage.sprint_eligible_tracks !== null ? `${coverage.sprint_eligible_tracks.toLocaleString('en-GB')} long enough for a sprint decision` : null,
    ].filter(Boolean).join(' · ')}</p>
  </div>
}

/** Missing values stay visibly Unavailable, muted so measured values stand out. */
function Value({ text }: { text: string }) {
  return text === 'Unavailable' ? <span className="text-slate-500">{text}</span> : <>{text}</>
}

export function PlayersPanel({ matchId, version, query, assignments, offset, onOffset, selected, onSelect, onView, sort, onSort }: {
  matchId: number; version: string; query: UseQueryResult<Page<PlayerAnalytics>>; assignments: TeamAssignment[] | undefined
  offset: number; onOffset: (offset: number) => void; selected: number | null; onSelect: (id: number) => void; onView: (view: TrackView) => void
  sort: PlayerSort; onSort: (sort: PlayerSort) => void
}) {
  const detail = useRef<HTMLDivElement>(null)
  const names = new Map((assignments ?? []).filter((row) => row.player_name).map((row) => [row.track_id, row.player_name]))
  function select(trackId: number) {
    onSelect(trackId)
    // The details sit below the table; bring them into view when they start off screen.
    window.setTimeout(() => {
      const element = detail.current
      const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      if (element && element.getBoundingClientRect().top > window.innerHeight - 160) element.scrollIntoView?.({ block: 'start', behavior: still ? 'auto' : 'smooth' })
    }, 0)
  }
  return <div className="space-y-6">
    <section className="panel min-w-0" aria-labelledby="players-heading">
      <h2 id="players-heading" className="flex items-center gap-2 text-xl font-semibold"><Activity aria-hidden="true" className="size-5 text-emerald-300" />Track analytics</h2>
      <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">Each row is a CV track: one tracked segment of someone's appearance, not a named footballer. Values are track-level estimates for the observed time only. Sorting applies to this page only.</p>
      <CoverageBanner matchId={matchId} version={version} />
      <ResultState query={query} name="Track analytics">{query.data && <>
        <div className="mt-5 flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Sort current page"><select className="field-input" value={sort.key} onChange={(e) => onSort({ ...sort, key: e.target.value as SortKey })}>
              <option value="track_id">Track ID</option><option value="active_duration_seconds">Observed duration</option><option value="total_distance_metres">Distance</option>
              <option value="average_speed_kmh">Average speed</option><option value="peak_speed_kmh">Peak speed</option><option value="sprint_count">Sprint count</option>
            </select></Field>
            <button className="button-secondary" aria-label="Reverse sort order" onClick={() => onSort({ ...sort, descending: !sort.descending })}>
              {sort.descending ? <ArrowDownWideNarrow aria-hidden="true" className="size-4" /> : <ArrowUpNarrowWide aria-hidden="true" className="size-4" />}
              {sort.descending ? 'Descending' : 'Ascending'}</button>
          </div>
          <p className="flex items-center gap-2 text-xs text-slate-400"><MousePointerClick aria-hidden="true" className="size-4 text-slate-500" />Select a track for details and its heatmap.</p>
        </div>
        {query.data.total > 0 && <p className="mt-3 text-xs text-slate-500 xl:hidden">Scroll the table sideways to see every metric; the Track column stays visible.</p>}
        {!query.data.total ? <p className="analytics-state">No analyzed tracks are available in this result.</p> : <div className="analytics-scroll mt-4" tabIndex={0} role="region" aria-label="Track metrics table">
          <table className="analytics-table"><caption className="sr-only">Observed movement metrics by CV Track ID</caption><thead><tr>
            {COLUMNS.map((label, index) => <th key={label} scope="col" className={index === 0 ? 'sticky left-0 z-10 bg-canvas' : index > 1 ? 'text-right' : undefined}>{label}</th>)}
          </tr></thead><tbody>{sortPlayers(query.data.items, sort).map((row) => {
            const active = selected === row.track_id
            return <tr key={row.track_id} className={`group ${active ? 'bg-surface-raised' : ''}`}>
              <th scope="row" className={`sticky left-0 z-10 ${active ? 'bg-surface-raised shadow-[inset_3px_0_0_var(--color-brand)]' : 'bg-surface group-hover:bg-surface-raised'}`}>
                <button className={`inline-flex items-center gap-2 whitespace-nowrap rounded font-medium underline-offset-4 hover:underline ${active ? 'text-emerald-200' : 'text-emerald-300'}`}
                  aria-label={`View Track ${row.track_id}`} aria-pressed={active} onClick={() => select(row.track_id)}>Track {row.track_id}</button>
                {names.get(row.track_id) && <span className="block text-xs font-normal text-slate-300">{names.get(row.track_id)}</span>}
              </th>
              <td><TeamBadge trackId={row.track_id} assignments={assignments} /></td>
              <td className="text-right"><Value text={duration(row.active_duration_seconds)} />
                {row.observed_coverage_percent !== null && <span className="block text-xs text-slate-400">{`${metric(row.observed_coverage_percent, '%')} of video`}</span>}
                {row.coverage_warning && <span className="mt-1 flex items-center justify-end gap-1 text-xs text-amber-200" title={row.coverage_warning}>
                <TriangleAlert aria-hidden="true" className="size-3 shrink-0" />Track fragment</span>}</td>
              <td className="text-right"><Value text={metric(movement(row.total_distance_metres, row), 'm')} /></td>
              <td className="text-right"><Value text={metric(row.average_speed_kmh, 'km/h')} /></td>
              <td className="text-right"><Value text={metric(row.peak_speed_kmh, 'km/h')} /></td>
              <td className="text-right"><Value text={sprintText(row)} /></td>
              <td className="text-right"><Value text={metric(row.sprint_eligible === false ? null : movement(row.sprint_distance_metres, row), 'm')} /></td>
            </tr>
          })}</tbody></table>
        </div>}
        <Pager total={query.data.total} offset={offset} onChange={onOffset} />
      </>}</ResultState>
    </section>
    <div ref={detail} className="scroll-mt-36">
      {selected === null ? <p className="analytics-state mt-0 flex items-center gap-3"><MousePointerClick aria-hidden="true" className="size-5 shrink-0 text-slate-500" />Select a track to inspect its details and heatmap.</p>
        : <PlayerDetail key={`${version}:${selected}`} matchId={matchId} version={version} trackId={selected} assignments={assignments} onView={onView} />}
    </div>
  </div>
}

function MetricGroup({ title, icon: Icon, children }: { title: string; icon: LucideIcon; children: ReactNode }) {
  return <div className="mt-6">
    <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-400"><Icon aria-hidden="true" className="size-4 text-slate-500" />{title}</h3>
    <dl className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">{children}</dl>
  </div>
}

function PlayerDetail({ matchId, version, trackId, assignments, onView }: {
  matchId: number; version: string; trackId: number; assignments: TeamAssignment[] | undefined; onView: (view: TrackView) => void
}) {
  const query = usePlayerDetail(matchId, version, trackId)
  const row = query.data
  const peakWindow = useTrackCoverage(matchId, version).data?.peak_speed_window_seconds ?? null
  return <section className="panel" aria-labelledby="track-detail-heading">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div className="flex min-w-0 items-center gap-3">
        <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-full bg-canvas text-sm font-semibold tabular-nums text-emerald-200 ring-2 ring-emerald-400/40">{trackId}</span>
        <div className="min-w-0"><p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">Selected track</p>
          <h2 id="track-detail-heading" className="text-xl font-semibold">Track {trackId} details</h2></div>
        <LinkedName name={assignments?.find((item) => item.track_id === trackId)?.player_name} />
      </div>
      <TeamBadge trackId={trackId} assignments={assignments} />
    </div>
    <ResultState query={query} name="Track details">{row && <>
      <div className="mt-5 flex flex-col gap-3 rounded-xl border border-emerald-400/20 bg-emerald-400/5 p-4 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-slate-300">Published result #{row.job_id}. Distances and speeds describe observed cleaned movement; gaps add no movement or time.</p>
        <div className="flex shrink-0 flex-wrap gap-2">
          <button className="button-primary" onClick={() => onView('heatmap')}><Flame aria-hidden="true" className="size-4" />View Track {trackId} heatmap</button>
          <button className="button-secondary" onClick={() => onView('path')}><Route aria-hidden="true" className="size-4" />Movement path</button>
        </div>
      </div>
      <CoverageSummary observed={row.active_duration_seconds} data={row} observations={row.usable_observation_count} />
      <MetricGroup title="Movement (this CV track only)" icon={Footprints}>
        <Metric label="Total distance" value={metric(movement(row.total_distance_metres, row), 'm')} />
        <Metric label="Observed duration" value={duration(row.active_duration_seconds)} hint="Sum of valid observed movement intervals, not minutes played." />
        <Metric label="Average speed" value={metric(row.average_speed_kmh, 'km/h')} />
        <Metric label="Peak speed" value={metric(row.peak_speed_kmh, 'km/h')} hint={peakWindow && row.peak_speed_kmh == null
          ? `No continuous run of at least ${peakWindow} s was measured on this track.` : peakBasis(peakWindow)} />
        <Metric label="Fastest single window (raw)" value={metric(row.max_speed_kmh, 'km/h')} hint={speedBasis(row.speed_window_seconds)} />
      </MetricGroup>
      <MetricGroup title="Sprints" icon={Zap}>
        <Metric label="Sprint count" value={sprintText(row)} hint={row.sprint_eligible === false
          ? 'No continuous run was long enough to decide whether a sprint occurred; this is not a measured zero.' : undefined} />
        <Metric label="Sprint distance" value={metric(row.sprint_eligible === false ? null : movement(row.sprint_distance_metres, row), 'm')} />
        <Metric label="Sprint duration" value={metric(row.sprint_eligible === false ? null : movement(row.sprint_duration_seconds, row), 's')} />
        <Metric label="Longest continuous run" value={metric(row.longest_continuous_seconds, 's')} />
      </MetricGroup>
      <MetricGroup title="Observation quality" icon={ListChecks}>
        <Metric label="Segments" value={row.segment_count} /><Metric label="Usable observations" value={row.usable_observation_count} />
        <Metric label="Valid intervals" value={row.valid_interval_count} /><Metric label="Excluded intervals" value={row.excluded_interval_count} />
      </MetricGroup>
    </>}</ResultState>
  </section>
}
