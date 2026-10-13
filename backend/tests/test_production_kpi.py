"""Production KPI validation math on synthetic inputs with known answers."""

import math
from collections import defaultdict

import pytest

from app.analytics.player import calculate_players
from app.analytics.trajectory_rows import CleanObservation
from app.core.config import Settings
from app.evaluation.production_kpi import (
    MatchedRun,
    MovementWindow,
    break_source,
    compare_runs,
    coverage_summary,
    error_summary,
    event_identity,
    identity_coverage,
    identity_transitions,
    integrate_speed,
    lifespan_summary,
    longest_absence,
    match_boxes,
    match_events,
    match_points,
    matched_runs,
    movement_errors,
    pitch_areas,
    point_detection_counts,
    point_tracking_metrics,
    position_errors,
    run_kpis,
    summarize,
    track_lifespans,
    transition_summary,
    window_pairs,
)
from app.schemas.trajectories import TrajectorySummary

# Code defaults: 0.2 s movement windows, 1 s sustained peak, sprints >= 7 m/s, >= 1 s.
SETTINGS = Settings(_env_file=None)


def provenance(points):
    return TrajectorySummary(
        source_rows=len(points),
        usable_rows=len(points),
        rejected_rows=0,
        outside_pitch_rows=0,
        jump_outlier_rows=0,
        invalid_temporal_rows=0,
        interpolated_rows=0,
        smoothed_rows=0,
        unique_tracks=1,
        segments=1,
        first_frame=points[0].frame,
        last_frame=points[-1].frame,
        coordinate_job_id=1,
        coordinate_attempt=0,
        pitch_length_metres=105,
        pitch_width_metres=68,
        max_plausible_speed_mps=12,
        max_gap_seconds=2,
        smoothing_window=1,
        smoothing_max_shift_metres=0,
    )


def window(track, start, end, distance=1.0):
    return MovementWindow(track, start, end, start / 25, end / 25, distance)


def test_position_errors_report_euclidean_and_signed_axis_errors():
    result = position_errors([((3.0, 4.0), (0.0, 0.0)), ((1.0, 1.0), (1.0, 1.0))])
    assert result["count"] == 2
    assert result["mean"] == pytest.approx(2.5)
    assert result["median"] == pytest.approx(2.5)
    assert result["rmse"] == pytest.approx(math.sqrt(12.5))
    assert result["max"] == pytest.approx(5)
    assert result["x"]["bias"] == pytest.approx(1.5)
    assert result["x"]["mae"] == pytest.approx(1.5)
    assert result["y"]["bias"] == pytest.approx(2)
    assert result["y"]["max_absolute"] == pytest.approx(4)
    assert position_errors([]) == {"count": 0}


def test_error_summary_keeps_the_sign_only_in_the_bias():
    result = error_summary([-2.0, 2.0, 4.0])
    assert result["bias"] == pytest.approx(4 / 3)
    assert result["mae"] == pytest.approx(8 / 3)
    assert result["median_absolute"] == pytest.approx(2)
    assert result["rmse"] == pytest.approx(math.sqrt(8))
    assert result["max_absolute"] == pytest.approx(4)
    with pytest.raises(ValueError):
        error_summary([math.nan])


def test_summarize_reports_quantiles_and_handles_empty_input():
    result = summarize([1, 2, 3, 4, 5])
    assert (result["min"], result["p25"], result["median"]) == (1, 2, 3)
    assert (result["p75"], result["max"], result["mean"]) == (4, 5, 3)
    assert summarize([]) == {"count": 0}


@pytest.mark.parametrize(
    "y,expected",
    [
        (2, ("far_side", "near_touchline")),
        (10, ("far_side",)),
        (40, ("middle",)),
        (66, ("near_camera", "near_touchline")),
    ],
)
def test_pitch_areas_use_depth_thirds_and_a_touchline_band(y, expected):
    assert pitch_areas((50, y), 105, 68) == expected


def test_match_boxes_is_one_to_one_and_thresholded():
    reference = [(0, 0, 10, 10), (20, 0, 30, 10)]
    predicted = [(21, 0, 31, 10), (0, 0, 10, 10), (100, 100, 110, 110)]
    pairs = sorted((a, b) for a, b, _ in match_boxes(reference, predicted))
    assert pairs == [(0, 1), (1, 0)]
    assert match_boxes(reference, [(5, 5, 15, 15)]) == []  # IoU 25/175
    assert match_boxes([], predicted) == []


def test_match_points_maximise_matches_within_the_threshold():
    reference = [(0.0, 0.0), (10.0, 0.0)]
    # Greedy nearest-first would pair (0,0)-(5,0) and leave (10,0) unmatched.
    predicted = [(5.0, 0.0), (-4.0, 0.0)]
    pairs = sorted(match_points(reference, predicted, 6.0))
    assert [(a, b) for a, b, _ in pairs] == [(0, 1), (1, 0)]
    assert [d for *_, d in pairs] == pytest.approx([4.0, 5.0])
    assert match_points(reference, [(30.0, 0.0)], 6.0) == []
    with pytest.raises(ValueError):
        match_points(reference, predicted, 0)


def test_point_detection_counts_score_each_frame_one_to_one():
    reference = {0: [(0.0, 0.0), (10.0, 0.0)], 5: [(0.0, 0.0)]}
    predicted = {0: [(1.0, 0.0), (1.5, 0.0)], 5: [], 10: [(3.0, 3.0)]}
    result = point_detection_counts([0, 5, 10], reference, predicted, 2.0)
    assert (result["tp"], result["fp"], result["fn"]) == (1, 2, 2)
    assert result["precision"] == pytest.approx(1 / 3)
    assert result["recall"] == pytest.approx(1 / 3)


def test_point_tracking_metrics_count_switches_and_identity_f1():
    reference = {f: [(1, (0.0, 0.0)), (2, (50.0, 0.0))] for f in range(4)}
    # Track 9 follows identity 1 for two frames, then track 8 takes over.
    predicted = {
        f: [(9 if f < 2 else 8, (1.0, 0.0)), (7, (50.0, 1.0))] for f in range(4)
    }
    result = point_tracking_metrics(range(4), reference, predicted, 5.0)
    assert result["num_switches"] == 1
    assert result["num_objects"] == 8 and result["num_misses"] == 0
    assert result["mota"] == pytest.approx(1 - 1 / 8)
    assert result["idf1"] == pytest.approx(0.75)
    assert result["num_unique_objects"] == 2


def test_track_lifespans_and_short_track_shares():
    rows = [(1, 0.0), (2, 0.0), (2, 1.0), (3, 3.0), (3, 0.0), (4, 5.0)]
    rows += [(4, 15.0), (5, 0.0), (5, 20.0)]
    spans = track_lifespans(rows)
    assert spans == {1: 0.0, 2: 1.0, 3: 3.0, 4: 10.0, 5: 20.0}
    summary = lifespan_summary(spans)
    assert (summary["median"], summary["max"]) == (3.0, 20.0)
    assert summary["percent_shorter_than"] == {"2s": 40.0, "5s": 60.0, "15s": 80.0}


def test_identity_coverage_counts_best_track_any_track_and_fragments():
    matches = [(f, 1, 7) for f in range(6)] + [(f, 1, 8) for f in range(6, 9)]
    first, second = identity_coverage({1: 10, 2: 4}, matches)
    assert (first.best_track, first.best_track_frames, first.fragments) == (7, 6, 2)
    assert first.best_track_share == pytest.approx(0.6)
    assert first.matched_share == pytest.approx(0.9)
    assert (second.best_track, second.fragments, second.matched_share) == (None, 0, 0)
    summary = coverage_summary([first, second])
    assert summary["total_fragments"] == 2
    assert summary["best_track_share_percent"]["max"] == pytest.approx(60)


def test_identity_coverage_breaks_ties_by_the_lowest_track_id():
    matches = [(0, 1, 9), (1, 1, 9), (2, 1, 3), (3, 1, 3)]
    assert identity_coverage({1: 4}, matches)[0].best_track == 3


def test_identity_coverage_rejects_double_matches_and_unknown_identities():
    with pytest.raises(ValueError):
        identity_coverage({1: 5}, [(0, 1, 7), (0, 1, 8)])
    with pytest.raises(ValueError):
        identity_coverage({1: 5}, [(0, 2, 7)])


def test_identity_transitions_classify_timing_and_the_tracks_involved():
    # Stride 5 and 30 frames of lost-track memory. Identity 1 is taken over by
    # track 9 (reported since frame 0) at the next processed frame, then appears
    # on a newly reported track after a 40-frame gap; identity 2 after 30 frames.
    matches = [(0, 1, 7), (5, 1, 7), (10, 1, 9), (50, 1, 11), (55, 1, 11)]
    matches += [(0, 2, 8), (30, 2, 12)]
    spans = {7: (0, 40), 8: (0, 0), 9: (0, 60), 11: (50, 55), 12: (30, 30)}
    first, second, third = identity_transitions(
        matches, spans, stride=5, buffer_frames=30
    )
    assert (first.reference_id, first.previous_track, first.track) == (1, 7, 9)
    assert first.timing == "next_processed_frame"
    assert not first.new_track and first.previous_track_continued
    assert second.timing == "beyond_track_buffer"
    assert second.new_track and second.previous_track_continued
    assert (third.reference_id, third.timing) == (2, "within_track_buffer")
    assert third.new_track and not third.previous_track_continued
    summary = transition_summary([first, second, third], [1, 2, 3], fps=25.0)
    assert summary["transitions"] == 3
    assert (
        summary["per_reference_identity"]["min"],
        summary["per_reference_identity"]["max"],
    ) == (0, 2)
    assert summary["timing_percent"] == pytest.approx(
        dict.fromkeys(
            ("next_processed_frame", "within_track_buffer", "beyond_track_buffer"),
            100 / 3,
        )
    )
    assert summary["to_new_track_percent"] == pytest.approx(200 / 3)
    assert summary["to_existing_track_percent"] == pytest.approx(100 / 3)
    assert summary["previous_track_continued_percent"] == pytest.approx(200 / 3)
    assert summary["gap_seconds"]["max"] == pytest.approx(1.6)


def test_break_source_separates_detector_absence_from_association_failures():
    # Tracker memory of 2 updates: a 3-update detection gap removes the track.
    assert longest_absence([True, False, False, True, False]) == 2
    assert break_source([True, False, False, False, True], 2, False, False) == (
        "A_detector_absence_beyond_memory",
        "A_detector_absence_beyond_memory",
    )
    assert break_source([True, False, False], 2, False, False)[0] == (
        "C_short_detection_gap_within_memory"
    )
    # Detections at every frame in between (or no frame in between at all).
    for between in ([True, True], []):
        assert break_source(between, 2, False, False)[0] == (
            "B_association_failed_with_continuous_detections"
        )
    assert break_source([], 2, False, True)[0] == "E_previous_track_still_near_player"
    # The far-side region takes precedence; the mechanism is kept alongside.
    assert break_source([False] * 5, 2, True, False) == (
        "D_far_side_region",
        "A_detector_absence_beyond_memory",
    )
    with pytest.raises(ValueError):
        break_source([], 0, False, False)


def test_identity_transitions_reject_double_matches_and_bad_parameters():
    with pytest.raises(ValueError):
        identity_transitions([(0, 1, 7), (0, 1, 8)], {7: (0, 0), 8: (0, 0)}, 5, 30)
    with pytest.raises(ValueError):
        identity_transitions([], {}, 0, 30)
    assert transition_summary([], [1], fps=25.0)["timing_percent"] == dict.fromkeys(
        ("next_processed_frame", "within_track_buffer", "beyond_track_buffer")
    )


@pytest.mark.parametrize(
    "times,expected",
    [
        ([0, 0.2, 0.4, 0.6], [(0, 1), (1, 2), (2, 3)]),
        ([k * 0.04 for k in range(11)], [(0, 5), (5, 10)]),
        # The run's remainder extends the last window.
        ([k * 0.04 for k in range(12)], [(0, 5), (5, 11)]),
        # A run shorter than one window is not measured.
        ([0, 0.1], []),
    ],
)
def test_window_pairs_follow_the_production_rule(times, expected):
    assert window_pairs(times, 0.2) == expected


def test_window_pairs_and_run_kpis_reproduce_production_analytics():
    # 25 Hz: 2 m/s, then 8 m/s for 1.2 s, then 2 m/s; production measures it.
    xs = [0.0]
    for k in range(1, 63):
        xs.append(xs[-1] + (0.32 if 20 <= k < 50 else 0.08))
    points = [CleanObservation(k, k / 25, 1, 1, (x, 10.0)) for k, x in enumerate(xs)]
    output = defaultdict(list)
    calculate_players(
        iter(points),
        provenance(points),
        SETTINGS,
        write=lambda name, row: output[name].append(row),
        progress=lambda *_: None,
    )
    pairs = window_pairs([p.timestamp for p in points], 0.2)
    produced = [(i.start_frame, i.end_frame) for i in output["intervals"]]
    assert produced == [(points[a].frame, points[b].frame) for a, b in pairs]
    windows = [
        MovementWindow(
            1,
            points[a].frame,
            points[b].frame,
            points[a].timestamp,
            points[b].timestamp,
            xs[b] - xs[a],
        )
        for a, b in pairs
    ]
    kpis = run_kpis(windows, SETTINGS)
    (player,) = output["players"]
    assert kpis.peak_speed == pytest.approx(player.peak_speed_mps)
    assert kpis.distance == pytest.approx(player.total_distance_metres)
    assert len(kpis.sprints) == player.sprint_count == 1


def test_matched_runs_split_on_unmatched_or_switched_identity():
    windows = [window(5, 0, 5), window(5, 5, 10), window(5, 10, 15)]
    windows += [window(5, 15, 20), window(6, 0, 5)]
    identity = {(0, 5): 1, (5, 5): 1, (10, 5): 1, (15, 5): 2, (20, 5): 2, (0, 6): 3}
    runs = matched_runs(windows, identity)
    assert [
        (r.track_id, r.reference_id, [(w.start_frame, w.end_frame) for w in r.windows])
        for r in runs
    ] == [(5, 1, [(0, 5), (5, 10)]), (5, 2, [(15, 20)])]
    assert runs[0].duration == pytest.approx(0.4)


def test_compare_runs_measure_the_reference_over_identical_windows():
    windows = tuple(
        MovementWindow(5, 5 * k, 5 * k + 5, 0.2 * k, 0.2 * k + 0.2, 1.6)
        for k in range(10)
    )
    (comparison,) = compare_runs([MatchedRun(5, 1, windows)], lambda *_: 1.2, SETTINGS)
    predicted, reference = comparison.predicted, comparison.reference
    assert predicted.distance == pytest.approx(16)
    assert reference.distance == pytest.approx(12)
    assert predicted.peak_speed == pytest.approx(8)
    assert reference.peak_speed == pytest.approx(6)
    assert len(predicted.sprints) == 1 and reference.sprints == ()
    errors = movement_errors([comparison], reference_seconds=20)
    assert errors["distance"]["pooled_relative_error_percent"] == pytest.approx(100 / 3)
    assert errors["share_of_reference_time_percent"] == pytest.approx(10)
    assert errors["peak_speed_mps"]["bias"] == pytest.approx(2)
    assert errors["average_speed_mps"]["mae"] == pytest.approx(2)


def test_runs_with_missing_reference_values_are_not_compared():
    run = MatchedRun(5, 1, (MovementWindow(5, 0, 5, 0, 0.2, 1.0),))
    assert compare_runs([run], lambda *_: None, SETTINGS) == []
    assert movement_errors([], 10) == {"segments": 0}


def test_match_events_are_one_to_one_by_identity_and_overlap():
    predicted = [(1, 0, 50), (2, 100, 150), (None, 10, 40)]
    result = match_events(predicted, [(1, 25, 75), (3, 0, 30)])
    assert (result["tp"], result["fp"], result["fn"]) == (1, 2, 1)
    assert result["precision"] == pytest.approx(1 / 3)
    assert result["recall"] == pytest.approx(0.5)
    assert result["f1"] == pytest.approx(0.4)
    double = match_events([(1, 0, 50), (1, 10, 60)], [(1, 0, 55)])
    assert (double["tp"], double["fp"], double["fn"]) == (1, 1, 0)
    assert match_events([], [])["f1"] is None


def test_event_identity_requires_a_majority_of_evaluated_frames():
    frames = [0, 5, 10, 15, 20]
    identity = {(0, 7): 1, (5, 7): 1, (10, 7): 1, (15, 7): 2}
    assert event_identity(7, 0, 20, identity, frames) == 1
    assert event_identity(7, 10, 20, identity, frames) is None
    assert event_identity(8, 0, 20, identity, frames) is None


def test_integrate_speed_is_trapezoidal_and_needs_every_frame():
    speeds = dict.fromkeys(range(26), 5.0)
    assert integrate_speed(speeds, 0, 25, 25) == pytest.approx(5)
    assert integrate_speed({0: 0.0, 1: 2.0, 2: 4.0}, 0, 2, 1) == pytest.approx(4)
    del speeds[10]
    assert integrate_speed(speeds, 0, 25, 25) is None
    assert integrate_speed(speeds, 5, 5, 25) is None
