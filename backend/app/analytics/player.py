"""Piecewise observed movement; bounded state per track and no upstream CV.

Peak speed and sprints (sustained_window_mean_v1). Within one continuous run of
measured movement windows (adjacent windows sharing endpoints):

* sustained speed over windows i..j = sum(distance) / sum(dt), where j is the
  first window at which the span lasts at least PLAYER_PEAK_SPEED_WINDOW_SECONDS
  (S, default 1.0 s). Peak speed is the maximum sustained speed over all runs.
  A single 0.2 s window carrying a 1-2 m position jump is diluted over S instead
  of becoming the track's maximum. Runs shorter than S give no peak.
* a sprint is a maximal union of overlapping spans whose sustained speed is at
  least the sprint threshold, trimmed to its first and last window that is
  itself above the threshold, lasting at least PLAYER_SPRINT_MIN_DURATION_SECONDS.
  A single slower window inside a fast run no longer ends the sprint; a single
  fast window inside a slow run cannot create one.
* a track is sprint-eligible only if some run lasts max(S, minimum duration);
  otherwise its sprint count is not a measured zero (sprint_eligible = False).

Nothing is interpolated: runs still end at rejected observations, segment
changes, excluded intervals and gaps beyond the saved maximum.
"""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import groupby

from pydantic import BaseModel

from app.analytics.heatmaps import OccupancyGrid
from app.analytics.trajectory_rows import CleanObservation
from app.core.config import Settings
from app.schemas.player_analytics import MovementInterval, SprintEvent, TrackAnalytics
from app.schemas.trajectories import TrajectorySummary

Writer = Callable[[str, BaseModel], None]
# Tolerance keeps e.g. five 0.04 s frames equal to 0.2 s.
EPSILON = 1e-9


@dataclass
class AnalyticsRun:
    source_rows: int = 0
    usable_rows: int = 0
    rejected_rows: int = 0
    unique_tracks: int = 0
    valid_intervals: int = 0
    excluded_intervals: int = 0
    sprint_events: int = 0
    heatmap_cells: int = 0
    sprint_eligible_tracks: int = 0


@dataclass(frozen=True)
class Window:
    segment_id: int
    start_frame: int
    end_frame: int
    start: float
    end: float
    dt: float
    distance: float

    @property
    def speed(self) -> float:
        return self.distance / self.dt


@dataclass(frozen=True)
class RunMetrics:
    duration: float
    peak: float | None
    sprints: list[SprintEvent]


def sustained_spans(
    windows: list[Window], span_seconds: float
) -> list[tuple[int, int, float]]:
    """(first, last, mean speed) of the shortest span >= span_seconds starting at
    each window, using prefix sums so long runs do not accumulate drift."""
    times, distances = [0.0], [0.0]
    for window in windows:
        times.append(times[-1] + window.dt)
        distances.append(distances[-1] + window.distance)
    spans, last = [], 0
    for first in range(len(windows)):
        last = max(last, first)
        while (
            last < len(windows)
            and times[last + 1] - times[first] + EPSILON < span_seconds
        ):
            last += 1
        if last == len(windows):
            break
        duration = times[last + 1] - times[first]
        spans.append((first, last, (distances[last + 1] - distances[first]) / duration))
    return spans


def run_metrics(track_id: int, windows: list[Window], settings: Settings) -> RunMetrics:
    """Peak speed and sprint events of one continuous run (see module docs)."""
    span = settings.player_peak_speed_window_seconds
    threshold = settings.player_sprint_speed_threshold_mps
    duration = sum(window.dt for window in windows)
    spans = sustained_spans(windows, span)
    peak = max((speed for *_, speed in spans), default=None)
    groups: list[list[int]] = []  # [first, last, index of fastest span]
    for index, (first, last, speed) in enumerate(spans):
        if speed + EPSILON < threshold:
            continue
        if groups and first <= groups[-1][1] + 1:
            group = groups[-1]
            group[1] = max(group[1], last)
            if speed > spans[group[2]][2]:
                group[2] = index
        else:
            groups.append([first, last, index])
    sprints = []
    for first, last, fastest in groups:
        while first <= last and windows[first].speed + EPSILON < threshold:
            first += 1
        while last >= first and windows[last].speed + EPSILON < threshold:
            last -= 1
        if first > last:
            continue
        chosen = windows[first : last + 1]
        length = sum(window.dt for window in chosen)
        if length + EPSILON < settings.player_sprint_min_duration_seconds:
            continue
        sprints.append(
            SprintEvent(
                track_id=track_id,
                segment_id=chosen[0].segment_id,
                start_frame=chosen[0].start_frame,
                end_frame=chosen[-1].end_frame,
                start_timestamp=chosen[0].start,
                end_timestamp=chosen[-1].end,
                duration_seconds=length,
                distance_metres=sum(window.distance for window in chosen),
                max_speed_mps=spans[fastest][2],
            )
        )
    return RunMetrics(duration, peak, sprints)


def calculate_players(
    observations: Iterable[CleanObservation],
    source: TrajectorySummary,
    settings: Settings,
    *,
    write: Writer,
    progress: Callable[[int, int], None],
) -> AnalyticsRun:
    """Phase 10 is ordered by track/time/frame. Never buffer a whole track/video.

    An interval requires adjacent usable observations in one segment. Rejection
    ends continuity even when Phase 10 assigned the same segment on either side.
    Physical limits come from the *saved cleaning run*, not newly changed settings.
    """
    run = AnalyticsRun()
    for track_id, points in groupby(observations, key=lambda row: row.track_id):
        _track(track_id, points, source, settings, run, write, progress)
    return run


def _track(
    track_id: int,
    points: Iterable[CleanObservation],
    source: TrajectorySummary,
    settings: Settings,
    run: AnalyticsRun,
    write: Writer,
    progress: Callable[[int, int], None],
) -> None:
    """Measure one track.

    A continuous run is consecutive valid usable pairs in one segment. Movement
    is measured between window endpoints at least PLAYER_SPEED_WINDOW_SECONDS
    apart (0 = every pair): `anchor` opens the current window and a closed window
    is held until the next one closes, so the run's remainder can extend it.
    Only one run's windows are buffered at a time.
    """
    window = settings.player_speed_window_seconds
    grid = OccupancyGrid(
        source.pitch_length_metres,
        source.pitch_width_metres,
        settings.player_heatmap_bins_x,
        settings.player_heatmap_bins_y,
    )
    previous = anchor = None
    held: tuple[CleanObservation, CleanObservation] | None = None
    current: list[Window] = []
    last_segment = segment_count = usable = interval_count = excluded = 0
    first_frame = last_frame = first_time = last_time = None
    duration = distance = 0.0
    maximum = peak = None
    longest = 0.0
    sprint_count = 0
    sprint_distance = sprint_duration = 0.0

    def measure(start: CleanObservation, end: CleanObservation) -> None:
        nonlocal interval_count, distance, duration, maximum
        dt = end.timestamp - start.timestamp
        step = math.dist(start.clean, end.clean)
        speed = step / dt
        interval = MovementInterval(
            track_id=track_id,
            segment_id=end.segment_id,
            start_frame=start.frame,
            end_frame=end.frame,
            start_timestamp=start.timestamp,
            end_timestamp=end.timestamp,
            start_x=start.clean[0],
            start_y=start.clean[1],
            end_x=end.clean[0],
            end_y=end.clean[1],
            dt_seconds=dt,
            distance_metres=step,
            speed_mps=speed,
            speed_kmh=speed * 3.6,
            above_sprint_threshold=speed >= settings.player_sprint_speed_threshold_mps,
        )
        write("intervals", interval)
        interval_count += 1
        distance += step
        duration += dt
        maximum = speed if maximum is None else max(maximum, speed)
        grid.add(start.clean, dt)
        current.append(
            Window(
                end.segment_id,
                start.frame,
                end.frame,
                start.timestamp,
                end.timestamp,
                dt,
                step,
            )
        )

    def end_run() -> None:
        """Measure the held window up to the run's last valid observation.

        A run shorter than the speed window yields no measurement: its
        displacement would be bounding-box jitter rather than movement.
        """
        nonlocal held, peak, longest, sprint_count, sprint_distance, sprint_duration
        if held is not None:
            measure(held[0], previous)
            held = None
        if current:
            metrics = run_metrics(track_id, current, settings)
            longest = max(longest, metrics.duration)
            if metrics.peak is not None:
                peak = metrics.peak if peak is None else max(peak, metrics.peak)
            for sprint in metrics.sprints:
                write("sprints", sprint)
                sprint_count += 1
                sprint_distance += sprint.distance_metres
                sprint_duration += sprint.duration_seconds
            current.clear()

    for point in points:
        run.source_rows += 1
        if point.clean is None:
            run.rejected_rows += 1
            end_run()
            previous = anchor = None
        else:
            run.usable_rows += 1
            usable += 1
            first_frame = (
                point.frame if first_frame is None else min(first_frame, point.frame)
            )
            last_frame = (
                point.frame if last_frame is None else max(last_frame, point.frame)
            )
            first_time = (
                point.timestamp
                if first_time is None
                else min(first_time, point.timestamp)
            )
            last_time = (
                point.timestamp
                if last_time is None
                else max(last_time, point.timestamp)
            )
            if point.segment_id != last_segment:
                segment_count += 1
                last_segment = point.segment_id
            if previous is None or point.segment_id != previous.segment_id:
                end_run()
                previous = anchor = point
            else:
                dt = point.timestamp - previous.timestamp
                step = math.dist(previous.clean, point.clean)
                speed = step / dt if dt > 0 else math.inf
                if (
                    not math.isfinite(speed)
                    or not 0 <= speed <= source.max_plausible_speed_mps
                    or not 0 < dt <= source.max_gap_seconds
                    or point.frame <= previous.frame
                ):
                    excluded += 1
                    end_run()
                    previous = anchor = (
                        point if dt > 0 and point.frame > previous.frame else None
                    )
                else:
                    previous = point
                    if point.timestamp - anchor.timestamp + EPSILON >= window:
                        if held is not None:
                            measure(*held)
                        held = (anchor, point)
                        anchor = point
                        if not window:
                            # Nothing can extend a per-pair measurement.
                            measure(*held)
                            held = None
        if run.source_rows % 256 == 0:
            progress(run.source_rows, source.source_rows)
    end_run()
    average = distance / duration if duration else None
    eligible = longest + EPSILON >= max(
        settings.player_peak_speed_window_seconds,
        settings.player_sprint_min_duration_seconds,
    )
    write(
        "players",
        TrackAnalytics(
            track_id=track_id,
            first_frame=first_frame,
            last_frame=last_frame,
            first_timestamp=first_time,
            last_timestamp=last_time,
            segment_count=segment_count,
            usable_observation_count=usable,
            valid_interval_count=interval_count,
            excluded_interval_count=excluded,
            active_duration_seconds=duration,
            total_distance_metres=distance,
            average_speed_mps=average,
            average_speed_kmh=average * 3.6 if average is not None else None,
            max_speed_mps=maximum,
            max_speed_kmh=maximum * 3.6 if maximum is not None else None,
            sprint_count=sprint_count,
            sprint_distance_metres=sprint_distance,
            sprint_duration_seconds=sprint_duration,
            peak_speed_mps=peak,
            peak_speed_kmh=peak * 3.6 if peak is not None else None,
            longest_continuous_seconds=longest,
            sprint_eligible=eligible,
        ),
    )
    for cell in grid.cells(track_id, duration):
        write("heatmaps", cell)
        run.heatmap_cells += 1
    run.unique_tracks += 1
    run.valid_intervals += interval_count
    run.excluded_intervals += excluded
    run.sprint_events += sprint_count
    run.sprint_eligible_tracks += eligible
    progress(run.source_rows, source.source_rows)
