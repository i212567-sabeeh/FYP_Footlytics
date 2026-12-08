"""Staff-linked players: eligibility, simultaneity and per-player totals.

A link names the footballer behind one CV track of the current tracking result.
Totals add only what the linked tracks measured: unlinked and unobserved periods
are never filled in. Tracks measured at the same moment cannot both be one
player, so links that would create such a pair are refused when the current
analytics show it, and reported when the analytics later reveal one.
"""

import math
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from itertools import combinations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.club_access import STAFF_ROLES, has_roles
from app.core.config import Settings
from app.core.teams import TrackTeam
from app.models.football import Match, Player, SquadMembership
from app.models.team_assignment import TrackTeamAssignment, player_name
from app.models.user import User
from app.schemas.linked_players import (
    LinkablePlayer,
    LinkedPlayerAnalytics,
    LinkedPlayersRead,
    OccupancyCell,
    PlayerHeatmapRead,
    PlayerPathRead,
)
from app.schemas.player_analytics import TrackAnalytics
from app.services import player_analytics_service as analytics
from app.services.domain_common import DomainError
from app.services.match_service import get_match
from app.services.result_inputs import current_result
from app.services.team_assignment_service import tracking_version

INELIGIBLE = (
    "Choose an active player from Team A's or Team B's active squad for this match."
)


def _sort_key(player: LinkablePlayer):
    return (
        player.teams[0] if player.teams else "z",
        player.shirt_number is None,
        player.shirt_number or 0,
        player.player_name.lower(),
        player.player_id,
    )


def squad_players(session: Session, match: Match) -> dict[int, LinkablePlayer]:
    """Active players in an active squad of Team A or Team B of this match."""
    teams = {match.team_a_id: TrackTeam.TEAM_A, match.team_b_id: TrackTeam.TEAM_B}
    found: dict[int, tuple[Player, dict[TrackTeam, int | None]]] = {}
    for membership, player in session.execute(
        select(SquadMembership, Player)
        .join(Player, Player.id == SquadMembership.player_id)
        .where(
            SquadMembership.club_id == match.club_id,
            SquadMembership.team_id.in_(teams),
            SquadMembership.is_active.is_(True),
            Player.club_id == match.club_id,
            Player.is_active.is_(True),
        )
    ).all():
        found.setdefault(player.id, (player, {}))[1][teams[membership.team_id]] = (
            membership.shirt_number
        )
    players = []
    for player_id, (player, shirts) in found.items():
        squad_teams = sorted(shirts)
        players.append(
            LinkablePlayer(
                player_id=player_id,
                player_name=player_name(player),
                teams=squad_teams,
                shirt_number=next(
                    (shirts[t] for t in squad_teams if shirts[t] is not None), None
                ),
            )
        )
    return {p.player_id: p for p in sorted(players, key=_sort_key)}


def list_linkable(session: Session, user: User, match_id: int) -> list[LinkablePlayer]:
    if not user.is_active or not has_roles(user, STAFF_ROLES):
        raise DomainError(403, "Staff access is required for player links.")
    return list(squad_players(session, get_match(session, user, match_id)).values())


def _links(session: Session, match: Match, settings: Settings) -> dict[int, list[int]]:
    """Player ID to linked Track IDs for the current tracking result."""
    tracks = current_result(session, match, "tracking", settings)
    links: dict[int, list[int]] = defaultdict(list)
    for player_id, track_id in session.execute(
        select(TrackTeamAssignment.player_id, TrackTeamAssignment.track_id)
        .where(
            TrackTeamAssignment.match_id == match.id,
            TrackTeamAssignment.tracking_version == tracking_version(tracks.version),
            TrackTeamAssignment.player_id.is_not(None),
        )
        .order_by(TrackTeamAssignment.player_id, TrackTeamAssignment.track_id)
    ).all():
        links[player_id].append(track_id)
    return dict(links)


def current_links(session: Session, match: Match, settings: Settings):
    """Linked players and their Track IDs; report inputs use this read."""
    links = _links(session, match, settings)
    return links, _people(session, match, links)


def _people(
    session: Session, match: Match, links: dict[int, list[int]]
) -> dict[int, LinkablePlayer]:
    # A linked player who later left the squad keeps the link, without a team.
    people = {k: v for k, v in squad_players(session, match).items() if k in links}
    missing = set(links) - set(people)
    for player in session.scalars(select(Player).where(Player.id.in_(missing))):
        people[player.id] = LinkablePlayer(
            player_id=player.id,
            player_name=player_name(player),
            teams=[],
            shirt_number=None,
        )
    return people


def _overlap(first: list[tuple[int, int]], second: list[tuple[int, int]]) -> bool:
    """Whether two time-ordered lists of frame spans share any moment."""
    i = j = 0
    while i < len(first) and j < len(second):
        if first[i][0] < second[j][1] and second[j][0] < first[i][1]:
            return True
        if first[i][1] <= second[j][1]:
            i += 1
        else:
            j += 1
    return False


def simultaneous_pairs(
    source: analytics.AnalyticsSource,
    groups: dict[int, list[int]],
    tracks: dict[int, TrackAnalytics],
) -> dict[int, list[tuple[int, int]]]:
    """Per group, pairs of its tracks whose measured intervals overlap in time.

    Observation extents rule most pairs out; intervals are read only for pairs
    whose extents overlap.
    """
    candidates = {
        key: [
            (a, b)
            for a, b in combinations(sorted(t for t in ids if t in tracks), 2)
            if tracks[a].first_frame is not None
            and tracks[b].first_frame is not None
            and tracks[a].first_frame < tracks[b].last_frame
            and tracks[b].first_frame < tracks[a].last_frame
        ]
        for key, ids in groups.items()
    }
    involved = {t for pairs in candidates.values() for pair in pairs for t in pair}
    if not involved:
        return candidates
    spans = analytics.intervals_by_track(
        source, {t: tracks[t] for t in sorted(involved)}
    )
    frames = {
        t: [(row.start_frame, row.end_frame) for row in rows]
        for t, rows in spans.items()
    }
    return {
        key: [pair for pair in pairs if _overlap(frames[pair[0]], frames[pair[1]])]
        for key, pairs in candidates.items()
    }


def check_link(
    session: Session,
    user: User,
    match: Match,
    version: str,
    track_id: int,
    player_id: int,
    settings: Settings,
) -> Player:
    """Refuse ineligible players and links that put one player in two places."""
    eligible = squad_players(session, match)
    if player_id not in eligible:
        raise DomainError(422, INELIGIBLE)
    others = session.scalars(
        select(TrackTeamAssignment.track_id).where(
            TrackTeamAssignment.match_id == match.id,
            TrackTeamAssignment.tracking_version == version,
            TrackTeamAssignment.player_id == player_id,
            TrackTeamAssignment.track_id != track_id,
        )
    ).all()
    if others:
        try:
            source = analytics._current(session, user, match.id, settings)
        except DomainError as error:
            # Without current analytics the check waits for them; the player
            # totals report any simultaneous pair once analytics are available.
            if error.status_code != 409:
                raise
            source = None
        if source is not None:
            ids = [track_id, *others]
            pairs = simultaneous_pairs(
                source, {0: ids}, analytics.tracks_by_id(source, set(ids))
            )[0]
            clash = next((pair for pair in pairs if track_id in pair), None)
            if clash is not None:
                other = clash[0] if clash[1] == track_id else clash[1]
                raise DomainError(
                    409,
                    f"Track {track_id} was measured at the same time as Track "
                    f"{other}, which is already linked to "
                    f"{eligible[player_id].player_name}. One player cannot be in "
                    "two places: link only tracks that follow each other.",
                )
    return session.get(Player, player_id)


def player_coverage(observed: float, video_duration: float | None) -> dict:
    coverage = analytics.observation_coverage(observed, video_duration)
    percent = coverage["observed_coverage_percent"]
    if observed <= 0:
        warning = "No measured movement on the linked tracks."
    elif percent is None:
        warning = coverage["coverage_warning"]
    elif percent < analytics.LOW_COVERAGE_PERCENT:
        warning = (
            f"Low coverage: the linked tracks measure {observed:.1f} s of a "
            f"{coverage['video_duration_seconds']:.0f} s video ({percent:.1f}%). "
            "Totals cover only that time; link more of this player's tracks for "
            "fuller totals."
        )
    else:
        warning = None
    return {**coverage, "coverage_warning": warning}


def _totals(rows: list[TrackAnalytics]) -> dict:
    duration = sum(row.active_duration_seconds for row in rows)
    distance = sum(row.total_distance_metres for row in rows)

    def highest(values):
        present = [value for value in values if value is not None]
        return max(present) if present else None

    return {
        "active_duration_seconds": duration,
        "total_distance_metres": distance,
        "average_speed_kmh": distance / duration * 3.6 if duration > 0 else None,
        "max_speed_kmh": highest(row.max_speed_kmh for row in rows),
        "peak_speed_kmh": highest(row.peak_speed_kmh for row in rows),
        "sprint_count": sum(row.sprint_count for row in rows),
        "sprint_distance_metres": sum(row.sprint_distance_metres for row in rows),
        "sprint_eligible_tracks": sum(row.sprint_eligible is not False for row in rows),
        "first_timestamp": min(
            (row.first_timestamp for row in rows if row.first_timestamp is not None),
            default=None,
        ),
        "last_timestamp": highest(row.last_timestamp for row in rows),
    }


@dataclass(frozen=True)
class LinkedInputs:
    source: analytics.AnalyticsSource
    links: dict[int, list[int]]
    people: dict[int, LinkablePlayer]
    # Saved metrics of every linked track the current analytics contain.
    tracks: dict[int, TrackAnalytics]


def _inputs(
    session: Session, user: User, match_id: int, settings: Settings
) -> LinkedInputs:
    source = analytics._current(session, user, match_id, settings)
    match = get_match(session, user, match_id)
    links, people = current_links(session, match, settings)
    linked = {track for tracks in links.values() for track in tracks}
    return LinkedInputs(source, links, people, analytics.tracks_by_id(source, linked))


def summarize(
    source: analytics.AnalyticsSource,
    links: dict[int, list[int]],
    people: dict[int, LinkablePlayer],
    tracks: dict[int, TrackAnalytics],
) -> list[LinkedPlayerAnalytics]:
    """Per-player totals over the linked tracks, Team A first, then by shirt."""
    pairs = simultaneous_pairs(source, links, tracks)
    items = []
    for player_id, track_ids in links.items():
        rows = [tracks[t] for t in track_ids if t in tracks]
        totals = _totals(rows)
        items.append(
            LinkedPlayerAnalytics(
                **people[player_id].model_dump(),
                track_ids=track_ids,
                analyzed_track_ids=[row.track_id for row in rows],
                **totals,
                **player_coverage(
                    totals["active_duration_seconds"], source.video_duration_seconds
                ),
                simultaneous_track_pairs=pairs[player_id],
            )
        )
    return sorted(items, key=_sort_key)


def list_linked_players(
    session: Session, user: User, match_id: int, settings: Settings
) -> LinkedPlayersRead:
    data = _inputs(session, user, match_id, settings)
    return LinkedPlayersRead(
        **data.source.identity,
        video_duration_seconds=analytics.observation_coverage(
            0, data.source.video_duration_seconds
        )["video_duration_seconds"],
        items=summarize(data.source, data.links, data.people, data.tracks),
    )


def _player(
    session: Session, user: User, match_id: int, player_id: int, settings: Settings
) -> tuple[LinkedInputs, list[int], dict[int, TrackAnalytics]]:
    data = _inputs(session, user, match_id, settings)
    if player_id not in data.links:
        raise DomainError(404, "This player is not linked to a current track.")
    track_ids = data.links[player_id]
    return data, track_ids, {t: data.tracks[t] for t in track_ids if t in data.tracks}


def _result_fields(data: LinkedInputs, player_id: int, track_ids, observed) -> dict:
    return {
        **data.source.identity,
        "player_id": player_id,
        "player_name": data.people[player_id].player_name,
        "track_ids": track_ids,
        "pitch_length_metres": data.source.summary.pitch_length_metres,
        "pitch_width_metres": data.source.summary.pitch_width_metres,
        **player_coverage(observed, data.source.video_duration_seconds),
    }


def get_player_heatmap(
    session: Session, user: User, match_id: int, player_id: int, settings: Settings
) -> PlayerHeatmapRead:
    data, track_ids, tracks = _player(session, user, match_id, player_id, settings)
    summary = data.source.summary
    seconds: dict[tuple[int, int], float] = defaultdict(float)
    bounds: dict[tuple[int, int], tuple[float, float, float, float]] = {}
    per_track: dict[int, float] = defaultdict(float)
    with closing(analytics._rows(data.source, "heatmaps")) as rows:
        for row in rows:
            if row.track_id not in tracks:
                continue
            if (
                row.x_bin >= summary.heatmap_bins_x
                or row.y_bin >= summary.heatmap_bins_y
            ):
                raise DomainError(409, analytics.UNAVAILABLE)
            key = (row.x_bin, row.y_bin)
            seconds[key] += row.occupancy_seconds
            bounds[key] = (row.x_min, row.x_max, row.y_min, row.y_max)
            per_track[row.track_id] += row.occupancy_seconds
    for track_id, track in tracks.items():
        if not math.isclose(
            per_track[track_id], track.active_duration_seconds, abs_tol=1e-9
        ):
            raise DomainError(409, analytics.UNAVAILABLE)
    total = sum(track.active_duration_seconds for track in tracks.values())
    cells = [
        OccupancyCell(
            x_bin=key[0],
            y_bin=key[1],
            x_min=bounds[key][0],
            x_max=bounds[key][1],
            y_min=bounds[key][2],
            y_max=bounds[key][3],
            occupancy_seconds=value,
            occupancy_fraction=min(1.0, value / total),
        )
        for key, value in sorted(seconds.items())
    ]
    return PlayerHeatmapRead(
        **_result_fields(data, player_id, track_ids, total),
        bins_x=summary.heatmap_bins_x,
        bins_y=summary.heatmap_bins_y,
        total_occupancy_seconds=total,
        cells=cells,
    )


def get_player_path(
    session: Session, user: User, match_id: int, player_id: int, settings: Settings
) -> PlayerPathRead:
    data, track_ids, tracks = _player(session, user, match_id, player_id, settings)
    found = analytics.intervals_by_track(data.source, tracks)
    rows = sorted(
        (row for track_rows in found.values() for row in track_rows),
        key=lambda row: (row.start_frame, row.track_id),
    )
    totals = _totals(list(tracks.values()))
    return PlayerPathRead(
        **_result_fields(data, player_id, track_ids, totals["active_duration_seconds"]),
        sprint_speed_threshold_mps=data.source.summary.sprint_speed_threshold_mps,
        measured_interval_count=len(rows),
        total_distance_metres=totals["total_distance_metres"],
        active_duration_seconds=totals["active_duration_seconds"],
        intervals=analytics.simplify_path(rows),
    )
