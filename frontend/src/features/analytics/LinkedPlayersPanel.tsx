import { useState } from 'react'
import { MousePointerClick, Tags, TriangleAlert, UsersRound } from 'lucide-react'
import { usePlayerHeatmap, usePlayerPath, useLinkedPlayers } from './api'
import { duration, metric, playerLabel } from './format'
import { HeatmapView, ViewSwitch, type TrackView } from './HeatmapPanel'
import { PathView } from './MovementPath'
import { TEAM_TONES } from './results'
import { ResultState } from './ResultState'
import { TEAM_LABELS, type LinkedPlayer } from './types'

const COLUMNS = ['Player', 'Team', 'Tracks', 'Observed', 'Distance', 'Average speed', 'Peak speed', 'Sprints'] as const

function Teams({ player }: { player: LinkedPlayer }) {
  if (!player.teams.length) return <span className="text-slate-500">Not in a current squad</span>
  return <span className="flex flex-wrap gap-1">{player.teams.map((team) => <span key={team}
    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${TEAM_TONES[team].badge}`}>
    <span aria-hidden="true" className={`size-1.5 rounded-full ${TEAM_TONES[team].dot}`} />{TEAM_LABELS[team]}</span>)}</span>
}

function sprints(player: LinkedPlayer): string {
  if (!player.analyzed_track_ids.length) return 'Unavailable'
  if (!player.sprint_eligible_tracks) return 'Insufficient coverage'
  const partial = player.sprint_eligible_tracks < player.analyzed_track_ids.length
  return `${player.sprint_count}${partial ? ` (${player.sprint_eligible_tracks} of ${player.analyzed_track_ids.length} tracks)` : ''}`
}

function Simultaneous({ player }: { player: LinkedPlayer }) {
  if (!player.simultaneous_track_pairs.length) return null
  return <p className="mt-1 flex items-start gap-1 text-xs text-amber-200"><TriangleAlert aria-hidden="true" className="mt-0.5 size-3 shrink-0" />
    {`Measured at the same time: ${player.simultaneous_track_pairs.map(([a, b]) => `Tracks ${a} and ${b}`).join('; ')}. At most one of each pair can be this player.`}</p>
}

function PlayerDetail({ matchId, version, player }: { matchId: number; version: string; player: LinkedPlayer }) {
  const [view, setView] = useState<TrackView>('heatmap')
  const heatmap = usePlayerHeatmap(matchId, version, view === 'heatmap' ? player.player_id : null)
  const path = usePlayerPath(matchId, version, view === 'path' ? player.player_id : null)
  return <section className="panel min-w-0" aria-labelledby="linked-detail-heading">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div className="min-w-0">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">Selected player</p>
        <h2 id="linked-detail-heading" className="text-xl font-semibold">{playerLabel(player)}</h2>
        <p className="mt-1 text-sm text-slate-400">{`Linked tracks: ${player.track_ids.join(', ')} · observed ${duration(player.active_duration_seconds)}`}</p>
      </div>
      <ViewSwitch view={view} onView={setView} />
    </div>
    <Simultaneous player={player} />
    {view === 'heatmap' ? <ResultState query={heatmap} name="Player heatmap">{heatmap.data && <HeatmapView data={heatmap.data} subject={player.player_name} />}</ResultState>
      : <ResultState query={path} name="Player movement path">{path.data && <PathView data={path.data} subject={player.player_name} />}</ResultState>}
  </section>
}

/** Totals over the tracks staff linked to each squad player. */
export function LinkedPlayersPanel({ matchId, version, onAssignments }: { matchId: number; version: string; onAssignments: () => void }) {
  const query = useLinkedPlayers(matchId, version)
  const [selected, setSelected] = useState<number | null>(null)
  const chosen = query.data?.items.find((player) => player.player_id === selected)
  return <div className="space-y-6">
    <section className="panel min-w-0" aria-labelledby="linked-heading">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 max-w-3xl">
          <h2 id="linked-heading" className="flex items-center gap-2 text-xl font-semibold"><UsersRound aria-hidden="true" className="size-5 text-emerald-300" />Linked players</h2>
          <p className="mt-2 text-sm leading-6 text-slate-400">Staff link CV tracks to squad players in Team Assignments; the system does not identify players. Totals add only the linked tracks' measured time, so unlinked or unobserved periods add nothing.</p>
        </div>
        <button type="button" className="button-secondary" onClick={onAssignments}><Tags aria-hidden="true" className="size-4" />Link tracks</button>
      </div>
      <ResultState query={query} name="Linked players">{query.data && (!query.data.items.length
        ? <p className="analytics-state">No tracks are linked to players yet. Open Team Assignments and choose a squad player for a track.</p>
        : <>
          <p className="mt-5 flex items-center gap-2 text-xs text-slate-400"><MousePointerClick aria-hidden="true" className="size-4 text-slate-500" />Select a player for their combined heatmap and movement path.</p>
          <div className="analytics-scroll mt-3" tabIndex={0} role="region" aria-label="Linked player totals table">
            <table className="analytics-table"><caption className="sr-only">Measured totals over each player's linked tracks</caption><thead><tr>
              {COLUMNS.map((label, index) => <th key={label} scope="col" className={index === 0 ? 'sticky left-0 z-10 bg-canvas' : index > 2 ? 'text-right' : undefined}>{label}</th>)}
            </tr></thead><tbody>{query.data.items.map((player) => {
              const active = player.player_id === selected
              return <tr key={player.player_id} className={`group ${active ? 'bg-surface-raised' : ''}`}>
                <th scope="row" className={`sticky left-0 z-10 ${active ? 'bg-surface-raised shadow-[inset_3px_0_0_var(--color-brand)]' : 'bg-surface group-hover:bg-surface-raised'}`}>
                  <button className="whitespace-nowrap rounded font-medium text-emerald-300 underline-offset-4 hover:underline" aria-pressed={active}
                    aria-label={`View ${player.player_name}`} onClick={() => setSelected(player.player_id)}>{playerLabel(player)}</button>
                  <Simultaneous player={player} />
                </th>
                <td><Teams player={player} /></td>
                <td className="tabular-nums">{player.track_ids.join(', ')}</td>
                <td className="text-right">{duration(player.active_duration_seconds)}
                  {player.observed_coverage_percent !== null && <span className="block text-xs text-slate-400">{`${metric(player.observed_coverage_percent, '%')} of video`}</span>}</td>
                <td className="text-right">{metric(player.analyzed_track_ids.length ? player.total_distance_metres : null, 'm')}</td>
                <td className="text-right">{metric(player.average_speed_kmh, 'km/h')}</td>
                <td className="text-right">{metric(player.peak_speed_kmh, 'km/h')}</td>
                <td className="text-right">{sprints(player)}</td>
              </tr>
            })}</tbody></table>
          </div>
        </>)}</ResultState>
    </section>
    {chosen && <PlayerDetail key={`${version}:${chosen.player_id}`} matchId={matchId} version={version} player={chosen} />}
  </div>
}
