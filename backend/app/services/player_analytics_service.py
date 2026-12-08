"""Protected, paginated track metrics and sparse occupancy from current bundles."""

import csv
import math
import re
from contextlib import closing
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.club_access import STAFF_ROLES, has_roles
from app.core.config import Settings
from app.core.jobs import JobType
from app.models.media import MatchVideo, ProcessingJob
from app.models.user import User
from app.schemas.football import Page
from app.schemas.player_analytics import (
    AnalyticsSummary,
    MovementInterval,
    PathInterval,
    TrackAnalytics,
    TrackAnalyticsRead,
    TrackCoverageSummary,
    TrackHeatmapRead,
    TrackPathRead,
)
from app.services.analytics_artifacts import MODELS, accepted_columns, read_rows
from app.services.domain_common import DomainError
from app.services.match_service import get_match
from app.services.result_inputs import SUCCESS
from app.services.storage_service import StorageService
from app.services.tracking_inputs import file_version
from app.services.trajectory_service import current_trajectories

UNAVAILABLE = "The player analytics bundle or summary is invalid or unavailable."
# Presentation thresholds (not validity scores): a track observed for less than
# this, or for under LOW_COVERAGE_PERCENT of the video, is flagged as a fragment.
SHORT_FRAGMENT_SECONDS = 15.0
LOW_COVERAGE_PERCENT = 20.0
# Longer paths are returned as merged connected windows: a 90-minute track at
# 0.2 s windows has tens of thousands of intervals.
PATH_INTERVAL_LIMIT = 2000


@dataclass(frozen=True)
class AnalyticsSource:
    job: ProcessingJob
    summary: AnalyticsSummary
    paths: dict[str, Path]
    video_duration_seconds: float | None = None

    @property
    def identity(self) -> dict:
        return {
            "match_id": self.job.match_id,
            "video_id": self.job.video_id,
            "job_id": self.job.id,
            "trajectory_job_id": self.summary.trajectory_job_id,
        }


def _current(
    session: Session, user: User, match_id: int, settings: Settings
) -> AnalyticsSource:
    if not user.is_active or not has_roles(user, STAFF_ROLES):
        raise DomainError(403, "Staff access is required for Track-ID analytics.")
    match = get_match(session, user, match_id)
    source = current_trajectories(session, match, settings)
    job = session.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.match_id == match_id,
            ProcessingJob.video_id == source.job.video_id,
            ProcessingJob.job_type == JobType.PLAYER_ANALYTICS,
            ProcessingJob.status.in_(SUCCESS),
        )
        .order_by(ProcessingJob.finished_at.desc(), ProcessingJob.id.desc())
    )
    if job is None:
        raise DomainError(409, "No player analytics results are available yet.")
    if job.trajectory_snapshot != source.version:
        raise DomainError(
            409, "Player analytics are stale. Analyze the current cleaned trajectories."
        )
    try:
        data = AnalyticsSummary.model_validate(job.analytics_summary)
        if (
            data.trajectory_job_id != source.job.id
            or data.trajectory_attempt != source.job.attempt
            or any(
                getattr(data, key) != getattr(source.summary, key)
                for key in (
                    "source_rows",
                    "usable_rows",
                    "rejected_rows",
                    "unique_tracks",
                    "pitch_length_metres",
                    "pitch_width_metres",
                    "max_plausible_speed_mps",
                    "max_gap_seconds",
                )
            )
        ):
            raise ValueError("Inconsistent analytics provenance")
        prefix = f"analytics/matches/{match_id}/videos/{job.video_id}/jobs/{job.id}/"
        relative = job.artifact_relative_path or ""
        if not re.fullmatch(rf"{prefix}attempt-{job.attempt}-[0-9a-f]{{32}}", relative):
            raise ValueError("Invalid bundle location")
        versions = job.analytics_summary["artifact_versions"]
        if set(versions) != set(MODELS):
            raise ValueError("Incomplete artifact manifest")
        storage = StorageService(settings)
        paths = {}
        for name in MODELS:
            path = storage.resolve(f"{relative}/{name}.csv")
            if file_version(path) != versions[name]:
                raise ValueError("Changed analytics artifact")
            with path.open(newline="", encoding="utf-8") as stream:
                header = tuple(next(csv.reader([stream.readline(4096)]), ()))
                if header not in accepted_columns(name):
                    raise ValueError("Invalid analytics columns")
            paths[name] = path
    except (OSError, ValueError, TypeError, KeyError, csv.Error, DomainError):
        raise DomainError(409, UNAVAILABLE) from None
    video = session.get(MatchVideo, job.video_id)
    return AnalyticsSource(job, data, paths, video.duration_seconds if video else None)


def _rows(source: AnalyticsSource, name: str):
    try:
        yield from read_rows(source.paths[name], name)
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(409, UNAVAILABLE) from None


def observation_coverage(observed: float, video_duration: float | None) -> dict:
    """Describe measured intervals relative to the whole source, never fill gaps.

    The 15 s / 20% flags are presentation cautions, not validity or quality scores.
    An unknown or inconsistent denominator is reported as unavailable, not clipped.
    """
    duration = (
        video_duration
        if video_duration is not None
        and math.isfinite(video_duration)
        and video_duration > 0
        else None
    )
    percent = (
        100 * observed / duration
        if duration is not None and observed <= duration
        else None
    )
    if observed <= 0:
        warning = (
            "No usable observed intervals; this CV track has no measured movement."
        )
    elif percent is None:
        warning = (
            "Coverage is unavailable; the video duration is missing or inconsistent."
        )
    elif observed < SHORT_FRAGMENT_SECONDS or percent < LOW_COVERAGE_PERCENT:
        kind = (
            "Short track fragment"
            if observed < SHORT_FRAGMENT_SECONDS
            else "Low coverage"
        )
        warning = (
            f"{kind}: track-level estimate. This CV track represents {observed:.1f} s "
            f"of a {duration:.0f} s video ({percent:.1f}%) and may be only one "
            "fragment of a player's appearance."
        )
    else:
        warning = None
    return {
        "video_duration_seconds": duration,
        "observed_coverage_percent": percent,
        "coverage_warning": warning,
    }


def list_players(
    session: Session,
    user: User,
    match_id: int,
    settings: Settings,
    offset: int,
    limit: int,
):
    source = _current(session, user, match_id, settings)
    with closing(_rows(source, "players")) as rows:
        items = [
            TrackAnalyticsRead(
                **row.model_dump(),
                **source.identity,
                **observation_coverage(
                    row.active_duration_seconds, source.video_duration_seconds
                ),
                speed_window_seconds=source.summary.speed_window_seconds,
            )
            for row in islice(rows, offset, offset + limit)
        ]
    return Page[TrackAnalyticsRead](
        items=items, total=source.summary.unique_tracks, offset=offset, limit=limit
    )


def _track(source: AnalyticsSource, track_id: int) -> TrackAnalytics:
    with closing(_rows(source, "players")) as rows:
        for row in rows:
            if row.track_id == track_id:
                return row
            if row.track_id > track_id:
                break
    raise DomainError(404, "Track analytics not found")


def get_player(
    session: Session, user: User, match_id: int, track_id: int, settings: Settings
):
    source = _current(session, user, match_id, settings)
    track = _track(source, track_id)
    return TrackAnalyticsRead(
        **track.model_dump(),
        **source.identity,
        **observation_coverage(
            track.active_duration_seconds, source.video_duration_seconds
        ),
        speed_window_seconds=source.summary.speed_window_seconds,
    )


def get_heatmap(
    session: Session, user: User, match_id: int, track_id: int, settings: Settings
):
    source = _current(session, user, match_id, settings)
    track = _track(source, track_id)
    cells = []
    with closing(_rows(source, "heatmaps")) as rows:
        for row in rows:
            if row.track_id > track_id:
                break
            if row.track_id == track_id:
                cells.append(row)
                if (
                    len(cells)
                    > source.summary.heatmap_bins_x * source.summary.heatmap_bins_y
                    or row.x_bin >= source.summary.heatmap_bins_x
                    or row.y_bin >= source.summary.heatmap_bins_y
                ):
                    raise DomainError(409, UNAVAILABLE)
    if not math.isclose(
        sum(cell.occupancy_seconds for cell in cells),
        track.active_duration_seconds,
        abs_tol=1e-9,
    ):
        raise DomainError(409, UNAVAILABLE)
    return TrackHeatmapRead(
        **source.identity,
        track_id=track_id,
        pitch_length_metres=source.summary.pitch_length_metres,
        pitch_width_metres=source.summary.pitch_width_metres,
        bins_x=source.summary.heatmap_bins_x,
        bins_y=source.summary.heatmap_bins_y,
        total_occupancy_seconds=track.active_duration_seconds,
        **observation_coverage(
            track.active_duration_seconds, source.video_duration_seconds
        ),
        cells=cells,
    )


def _path_interval(rows: list[MovementInterval]) -> PathInterval:
    first, last = rows[0], rows[-1]
    distance = sum(row.distance_metres for row in rows)
    seconds = sum(row.dt_seconds for row in rows)
    return PathInterval(
        track_id=first.track_id,
        segment_id=first.segment_id,
        start_frame=first.start_frame,
        end_frame=last.end_frame,
        start_timestamp=first.start_timestamp,
        end_timestamp=last.end_timestamp,
        start_x=first.start_x,
        start_y=first.start_y,
        end_x=last.end_x,
        end_y=last.end_y,
        distance_metres=distance,
        speed_kmh=first.speed_kmh if len(rows) == 1 else distance / seconds * 3.6,
        above_sprint_threshold=any(row.above_sprint_threshold for row in rows),
        merged_intervals=len(rows),
    )


def simplify_path(
    rows: list[MovementInterval], limit: int = PATH_INTERVAL_LIMIT
) -> list[PathInterval]:
    """Merge runs of connected windows so a long path stays near `limit` items.

    Windows join only within one track and segment and when one starts at the
    frame where the previous one ended, so a gap or an excluded interval is never
    bridged.
    """
    size = max(1, math.ceil(len(rows) / limit))
    path: list[PathInterval] = []
    group: list[MovementInterval] = []
    for row in rows:
        if group and (
            len(group) == size
            or row.track_id != group[-1].track_id
            or row.segment_id != group[-1].segment_id
            or row.start_frame != group[-1].end_frame
        ):
            path.append(_path_interval(group))
            group = []
        group.append(row)
    if group:
        path.append(_path_interval(group))
    return path


def intervals_by_track(
    source: AnalyticsSource, tracks: dict[int, TrackAnalytics]
) -> dict[int, list[MovementInterval]]:
    """The saved intervals of some tracks, each checked against its metrics."""
    found: dict[int, list[MovementInterval]] = {track_id: [] for track_id in tracks}
    last = max(tracks, default=0)
    with closing(_rows(source, "intervals")) as stream:
        for row in stream:
            if row.track_id > last:
                break
            if row.track_id in found:
                found[row.track_id].append(row)
    for track_id, rows in found.items():
        track = tracks[track_id]
        if len(rows) != track.valid_interval_count or not math.isclose(
            sum(row.distance_metres for row in rows),
            track.total_distance_metres,
            rel_tol=1e-9,
            abs_tol=1e-6,
        ):
            raise DomainError(409, UNAVAILABLE)
    return found


def tracks_by_id(
    source: AnalyticsSource, track_ids: set[int]
) -> dict[int, TrackAnalytics]:
    """Saved metrics for the requested tracks that the analytics contain."""
    found = {}
    with closing(_rows(source, "players")) as rows:
        for row in rows:
            if row.track_id in track_ids:
                found[row.track_id] = row
    return found


def get_path(
    session: Session, user: User, match_id: int, track_id: int, settings: Settings
) -> TrackPathRead:
    source = _current(session, user, match_id, settings)
    track = _track(source, track_id)
    rows = intervals_by_track(source, {track_id: track})[track_id]
    return TrackPathRead(
        **source.identity,
        track_id=track_id,
        pitch_length_metres=source.summary.pitch_length_metres,
        pitch_width_metres=source.summary.pitch_width_metres,
        sprint_speed_threshold_mps=source.summary.sprint_speed_threshold_mps,
        measured_interval_count=len(rows),
        total_distance_metres=track.total_distance_metres,
        active_duration_seconds=track.active_duration_seconds,
        **observation_coverage(
            track.active_duration_seconds, source.video_duration_seconds
        ),
        intervals=simplify_path(rows),
    )


def summarize_coverage(
    rows: list[TrackAnalytics], source: AnalyticsSource
) -> TrackCoverageSummary:
    """Coverage statistics of the current tracks; shared by the API and the PDF."""
    durations = sorted(row.active_duration_seconds for row in rows)
    count = len(durations)
    total = sum(durations)
    video = observation_coverage(total, source.video_duration_seconds)[
        "video_duration_seconds"
    ]
    short = sum(value < SHORT_FRAGMENT_SECONDS for value in durations)
    summary = source.summary
    median = None
    if count:
        middle = count // 2
        median = (
            durations[middle]
            if count % 2
            else (durations[middle - 1] + durations[middle]) / 2
        )
    mean_tracks = total / video if video else None
    if not count:
        warning = "No CV tracks were analyzed in this result."
    else:
        warning = (
            f"Track IDs are CV track fragments, not footballers. {count} tracks were "
            f"measured; the median track was observed for {median:.1f} s"
            + (f" of a {video:.0f} s video" if video else "")
            + f", and {short} of {count} ({100 * short / count:.0f}%) are shorter "
            f"than {SHORT_FRAGMENT_SECONDS:.0f} s. Per-track values are "
            "track-level estimates, not complete player performances."
        )
    return TrackCoverageSummary(
        **{k: v for k, v in source.identity.items() if k != "trajectory_job_id"},
        video_duration_seconds=video,
        track_count=count,
        measured_track_count=sum(row.valid_interval_count > 0 for row in rows),
        total_observed_seconds=total,
        mean_simultaneous_tracks=mean_tracks,
        median_observed_seconds=median,
        p90_observed_seconds=durations[max(0, math.ceil(0.9 * count) - 1)]
        if count
        else None,
        longest_observed_seconds=durations[-1] if count else None,
        short_fragment_seconds=SHORT_FRAGMENT_SECONDS,
        short_fragment_count=short,
        short_fragment_percent=100 * short / count if count else None,
        sprint_eligible_tracks=summary.sprint_eligible_tracks,
        speed_window_seconds=summary.speed_window_seconds,
        peak_speed_window_seconds=summary.peak_speed_window_seconds,
        sprint_speed_threshold_mps=summary.sprint_speed_threshold_mps,
        sprint_min_duration_seconds=summary.sprint_min_duration_seconds,
        sprint_method=summary.sprint_method,
        warning=warning,
    )


def coverage_summary(
    session: Session, user: User, match_id: int, settings: Settings
) -> TrackCoverageSummary:
    source = _current(session, user, match_id, settings)
    with closing(_rows(source, "players")) as rows:
        return summarize_coverage(list(rows), source)
