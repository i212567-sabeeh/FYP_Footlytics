"""SoccerTrack (2022) validation math on synthetic inputs with known answers."""

import math

import numpy as np
import pytest

from app.core.config import Settings
from app.evaluation.production_kpi import match_events, run_kpis
from app.evaluation.soccertrack2022 import (
    TimeModel,
    apply_homography,
    centre,
    drone_time,
    fit_homography,
    foot,
    gnss_identity,
    interpolate_series,
    leave_one_out_errors,
    local_metres,
    match_events_with_tolerance,
    movement_windows,
    moving_average,
    pair_events,
    preprocess_gnss,
    regularise,
    reject_implausible,
    scale_box,
    velocity_offset,
    wide_time,
)

# Code defaults: 0.2 s movement windows, 1 s sustained peak, sprints >= 7 m/s, >= 1 s.
SETTINGS = Settings(_env_file=None)


def test_wide_view_labels_are_25_fps_cuts_of_30_fps_footage():
    assert wide_time(360, 1) == 300.0
    assert wide_time(390, 1) == 325.0  # 750 frames later, at 30 fps
    assert wide_time(360, 750) == pytest.approx(300 + 749 / 30)
    assert drone_time(300, 1) == 300.0
    assert drone_time(330, 31) == pytest.approx(331.0)


def test_gnss_identities_shift_by_two_within_each_team():
    assert gnss_identity(("0", "0")) == ("0", "2")
    assert gnss_identity(("1", "9")) == ("1", "0")
    assert gnss_identity(("1", "10")) == ("1", "1")


def test_time_model_maps_and_inverts():
    model = TimeModel(wide_offset=0.44, wide_drift=0.0007, gnss_offset=-1.03)
    assert model.drone(300.0) == pytest.approx(300.44)
    assert model.drone(400.0) == pytest.approx(400.44 + 0.07)
    assert model.gnss(300.0) == pytest.approx(301.47)
    times = np.array([300.0, 451.3, 599.9])
    assert model.wide_from_drone(model.drone(times)) == pytest.approx(times)
    assert model.wide_from_gnss(model.gnss(times)) == pytest.approx(times)


def circling(phase: float, times: np.ndarray, bias=(0.0, 0.0)) -> np.ndarray:
    return np.column_stack(
        [
            50 + 8 * np.cos(0.7 * times + phase) + bias[0],
            34 + 5 * np.sin(0.9 * times + phase) + bias[1],
        ]
    )


def test_velocity_offset_recovers_a_shift_despite_position_bias():
    times = np.arange(0.0, 40.0, 1 / 30)
    gnss_times = np.arange(0.0, 40.0, 0.1)
    source = {(str(i), "1"): (times, circling(i, times)) for i in range(4)}
    # Target time t + 0.4 shows the source at time t, 2 m away.
    target = {
        identity: (gnss_times, circling(i, gnss_times - 0.4, bias=(2.0, -1.5)))
        for i, identity in enumerate(source)
    }
    offset, error = velocity_offset(source, target, (5.0, 30.0), np.arange(-1, 1, 0.02))
    assert offset == pytest.approx(0.4, abs=0.02)
    assert error < 0.05


def test_duplicate_gnss_timestamps_are_averaged():
    times, values = regularise(
        [0.0, 0.1, 0.1, 0.2], np.array([[0, 0], [1, 1], [3, 3], [4, 4]]), 0.1
    )
    assert times == pytest.approx([0.0, 0.1, 0.2])
    assert values[1] == pytest.approx([2.0, 2.0])


def test_single_missing_gnss_sample_is_interpolated_longer_gaps_stay_open():
    times, values = regularise(
        [0.0, 0.1, 0.3, 0.4, 0.8],
        np.array([[0, 0], [1, 0], [3, 0], [4, 0], [8, 0]], dtype=float),
        0.1,
    )
    assert len(times) == 9
    assert values[2] == pytest.approx([2.0, 0.0])
    assert np.isnan(values[5:8]).all()
    assert values[8] == pytest.approx([8.0, 0.0])


def test_implausible_spikes_are_removed_and_smoothing_needs_a_full_window():
    values = np.array([[0, 0], [0.5, 0], [9, 0], [1.5, 0], [2, 0]], dtype=float)
    cleaned = reject_implausible(values, 0.1, 12.0)
    assert np.isnan(cleaned[2]).all()
    assert np.isfinite(np.delete(cleaned, 2, axis=0)).all()
    smooth = moving_average(np.array([[0, 0], [1, 0], [2, 0], [np.nan, 0]]), 3)
    assert np.isnan(smooth[0]).all() and np.isnan(smooth[2]).all()
    assert smooth[1] == pytest.approx([1.0, 0.0])
    with pytest.raises(ValueError):
        moving_average(values, 4)


def test_gnss_preprocessing_chain_keeps_a_straight_line_straight():
    times = np.round(np.arange(0, 3.0001, 0.1), 3)
    times = np.delete(times, 7)  # one missing sample
    points = np.column_stack([5.0 * times, np.zeros_like(times)])
    grid, smooth = preprocess_gnss(times, points, 0.1, 12.0, 5)
    finite = np.isfinite(smooth).all(axis=1)
    assert len(grid) == 31 and finite.sum() == 27  # two samples lost at each end
    assert smooth[finite, 0] == pytest.approx(5.0 * grid[finite])


def test_gnss_coordinates_convert_to_local_metres():
    origin = (60.0, 10.0)
    east_north = local_metres(
        np.array([60.0 + 1e-5, 60.0]), np.array([10.0, 10.0 + 1e-5]), origin
    )
    assert east_north[0] == pytest.approx([0.0, 1.1132], abs=1e-4)
    assert east_north[1] == pytest.approx([0.5566, 0.0], abs=1e-4)


def test_pitch_homography_is_recovered_from_keypoints():
    matrix = np.array([[0.02, 0.001, -3.0], [0.0005, 0.06, -20.0], [0.0, 1e-5, 1.0]])
    image = np.array(
        [[x, y] for x in (100.0, 900.0, 1700.0, 2500.0) for y in (420.0, 600.0, 900.0)]
    )
    pitch = apply_homography(matrix, image)
    fitted = fit_homography(image, pitch)
    assert apply_homography(fitted, image) == pytest.approx(pitch, abs=1e-6)
    assert leave_one_out_errors(image, pitch).max() < 1e-4  # 0.1 mm


def test_boxes_scale_with_the_frame_and_keep_their_ground_point():
    box = scale_box((1000.0, 500.0, 20.0, 40.0), 2560 / 6500, 0.394)
    assert box == pytest.approx((393.846, 197.0, 7.877, 15.76), abs=1e-3)
    assert foot((10.0, 20.0, 4.0, 8.0)) == (12.0, 28.0)
    assert centre((10.0, 20.0, 4.0, 8.0)) == (12.0, 24.0)


def test_interpolation_never_bridges_gaps_or_missing_values():
    times = np.array([0.0, 0.1, 0.2, 1.2, 1.3])
    points = np.array([[0, 0], [1, 0], [np.nan, np.nan], [12, 0], [13, 0]])
    values = interpolate_series(
        times, points, np.array([0.05, 0.15, 0.7, 1.25, 2.0]), 0.5
    )
    assert values[0] == pytest.approx([0.5, 0.0])
    assert np.isnan(values[1:3]).all() and np.isnan(values[4]).all()
    assert values[3] == pytest.approx([12.5, 0.0])


def test_distance_integrates_production_windows_within_finite_runs():
    times = np.round(np.arange(0, 3.0001, 0.1), 3)
    points = np.column_stack([4.0 * times, np.zeros_like(times)])
    runs = movement_windows(7, times, points, 0.2)
    assert len(runs) == 1
    assert sum(w.distance for w in runs[0]) == pytest.approx(12.0)
    assert {round(w.dt, 6) for w in runs[0]} == {0.2}
    points[15] = np.nan
    split = movement_windows(7, times, points, 0.2)
    assert len(split) == 2
    assert sum(w.distance for run in split for w in run) == pytest.approx(11.2)


def burst(seconds: float) -> list:
    """3 m/s, then ``seconds`` at 8 m/s, then 3 m/s again (10 Hz samples)."""
    times = np.round(np.arange(0, 6.0001, 0.1), 3)
    speed = np.where((times > 2.0) & (times <= 2.0 + seconds + 1e-9), 8.0, 3.0)
    x = np.concatenate([[0.0], np.cumsum(speed[1:] * 0.1)])
    return movement_windows(3, times, np.column_stack([x, np.zeros_like(x)]), 0.2)[0]


def test_average_speed_sustained_peak_and_sprints_use_the_production_rule():
    kpis = run_kpis(burst(1.2), SETTINGS)
    assert kpis.distance == pytest.approx(3.0 * 4.8 + 8.0 * 1.2)
    assert kpis.average_speed == pytest.approx(kpis.distance / 6.0)
    assert kpis.peak_speed == pytest.approx(8.0)
    assert len(kpis.sprints) == 1
    short = run_kpis(burst(0.6), SETTINGS)
    assert short.peak_speed == pytest.approx((8.0 * 0.6 + 3.0 * 0.4) / 1.0)
    assert short.peak_speed < 7 and not short.sprints


def test_sprint_events_match_by_identity_with_a_time_tolerance():
    reference = [(101, 100, 160), (102, 400, 450)]
    predicted = [(101, 170, 200), (102, 300, 330), (None, 100, 160), (103, 400, 450)]
    assert match_events(predicted, reference)["tp"] == 0
    result = match_events_with_tolerance(predicted, reference, 15)
    assert (result["tp"], result["fp"], result["fn"]) == (1, 3, 1)
    assert pair_events(predicted, reference, 15) == [(0, 0)]
    # One-to-one: the larger overlap wins.
    pairs = pair_events([(101, 90, 110), (101, 120, 170)], reference, 0)
    assert pairs == [(1, 0)]
    with pytest.raises(ValueError):
        pair_events(predicted, reference, -1)
    assert math.isclose(result["precision"], 0.25)
