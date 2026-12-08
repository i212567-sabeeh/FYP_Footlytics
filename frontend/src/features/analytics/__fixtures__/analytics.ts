// Deterministic API fixtures for tests/browser review only; never imported by the app.
import type { User } from '../../auth/types'
import type { FootballMatch } from '../../football/types'
import type { MatchVideo, ProcessingJob } from '../../media/types'
import type { BallResult, EventsResult, LinkablePlayer, LinkedPlayers, MatchEvent, PlayerAnalytics, PlayerHeatmap, TeamAnalytics, TeamAssignment, TeamSnapshot, TrackCoverageSummary, TrackHeatmap,
  TrackPath, TrajectoryResult } from '../types'

export const date = '2026-10-04T12:00:00Z'
export const user: User = { id: 1, email: 'analytics@example.com', full_name: 'Analytics Coach', roles: ['coach'], is_active: true, created_at: date, updated_at: date }
export const match: FootballMatch = {
  id: 1, club_id: 1, club: { id: 1, name: 'Fixture Club', is_active: true }, title: 'Analytics Test Match', team_a_id: 1, team_b_id: 2,
  team_a: { id: 1, club_id: 1, name: 'Fixture Blue', is_active: true }, team_b: { id: 2, club_id: 1, name: 'Fixture Amber', is_active: true },
  match_format: '5v5', match_date: date, pitch_length_metres: 40, pitch_width_metres: 20, venue: null, notes: null,
  is_archived: false, created_by_user_id: 1, created_by: { id: 1, full_name: user.full_name }, created_at: date, updated_at: date,
}
export const video: MatchVideo = { id: 2, match_id: 1, original_filename: 'fixture-match.mp4', file_size_bytes: 1024,
  width: 640, height: 360, fps: 30, duration_seconds: 300, frame_count: 9000, mime_type: 'video/mp4',
  codec: 'h264', container_format: 'mp4', uploaded_by_user_id: 1, sha256: null, warning_message: null, created_at: date, updated_at: date }
export const job: ProcessingJob = { id: 11, match_id: 1, video_id: 2, job_type: 'player_analytics', status: 'completed', progress_percent: 100,
  current_stage: 'completed', created_by_user_id: 1, started_at: date, finished_at: date, error_message: null, warning_message: null,
  retry_count: 0, created_at: date, updated_at: date }
export const player: PlayerAnalytics = {
  video_duration_seconds: 300, observed_coverage_percent: 21.6666666666667, coverage_warning: null,
  match_id: 1, video_id: 2, job_id: 11, trajectory_job_id: 10, track_id: 3, first_frame: 0, last_frame: 2400,
  first_timestamp: 0, last_timestamp: 80, segment_count: 2, usable_observation_count: 101, valid_interval_count: 99, excluded_interval_count: 1,
  active_duration_seconds: 65, total_distance_metres: 123.45, average_speed_mps: 123.45 / 65, average_speed_kmh: 123.45 / 65 * 3.6,
  max_speed_mps: 7.5, max_speed_kmh: 27, sprint_count: 2, sprint_distance_metres: 30.5, sprint_duration_seconds: 4.2,
  speed_window_seconds: 0.2, peak_speed_mps: 6.5, peak_speed_kmh: 23.4, longest_continuous_seconds: 40, sprint_eligible: true,
}
export const players: PlayerAnalytics[] = [player, { ...player, track_id: 17, observed_coverage_percent: 0, coverage_warning: 'No usable observed intervals.', total_distance_metres: 0,
  segment_count: 1, usable_observation_count: 1, valid_interval_count: 0, excluded_interval_count: 0, last_frame: 0, last_timestamp: 0,
  average_speed_mps: null, average_speed_kmh: null, max_speed_mps: null, max_speed_kmh: null,
  active_duration_seconds: 0, sprint_count: 0, sprint_distance_metres: 0, sprint_duration_seconds: 0,
  peak_speed_mps: null, peak_speed_kmh: null, longest_continuous_seconds: 0, sprint_eligible: false }]
export const coverage: TrackCoverageSummary = { match_id: 1, video_id: 2, job_id: 11, video_duration_seconds: 300,
  track_count: 2, measured_track_count: 1, total_observed_seconds: 65, mean_simultaneous_tracks: 65 / 300,
  median_observed_seconds: 32.5, p90_observed_seconds: 65, longest_observed_seconds: 65, short_fragment_seconds: 15,
  short_fragment_count: 1, short_fragment_percent: 50, sprint_eligible_tracks: 1, speed_window_seconds: 0.2,
  peak_speed_window_seconds: 1, sprint_speed_threshold_mps: 7, sprint_min_duration_seconds: 1, sprint_method: 'sustained_window_mean_v1',
  warning: 'Track IDs are CV track fragments, not footballers. 2 tracks were measured.' }
export const assignments: TeamAssignment[] = [
  { match_id: 1, tracking_job_id: 7, track_id: 3, automatic_team: 'team_a', automatic_confidence: 0.9,
    manual_team: null, effective_team: 'team_a', updated_by_user_id: null, created_at: date, updated_at: date },
  { match_id: 1, tracking_job_id: 7, track_id: 17, automatic_team: 'unknown', automatic_confidence: 0,
    manual_team: null, effective_team: 'unknown', updated_by_user_id: null, created_at: date, updated_at: date },
]
export const heatmap: TrackHeatmap = {
  video_duration_seconds: 300, observed_coverage_percent: 21.6666666666667, coverage_warning: null,
  match_id: 1, video_id: 2, job_id: 11, trajectory_job_id: 10, track_id: 3,
  pitch_length_metres: 40, pitch_width_metres: 20, bins_x: 4, bins_y: 4,
  method: 'interval_start_time_weighted', total_occupancy_seconds: 65,
  cells: [
    { track_id: 3, x_bin: 1, y_bin: 2, x_min: 10, x_max: 20, y_min: 10, y_max: 15, occupancy_seconds: 13, occupancy_fraction: 0.2 },
    { track_id: 3, x_bin: 3, y_bin: 0, x_min: 30, x_max: 40, y_min: 0, y_max: 5, occupancy_seconds: 52, occupancy_fraction: 0.8 },
  ],
}
export const path: TrackPath = {
  video_duration_seconds: 300, observed_coverage_percent: 21.6666666666667, coverage_warning: null,
  match_id: 1, video_id: 2, job_id: 11, trajectory_job_id: 10, track_id: 3,
  pitch_length_metres: 40, pitch_width_metres: 20, sprint_speed_threshold_mps: 7,
  measured_interval_count: 4, total_distance_metres: 9, active_duration_seconds: 2, method: 'measured_intervals_v1',
  intervals: [
    { track_id: 3, segment_id: 1, start_frame: 0, end_frame: 5, start_timestamp: 12, end_timestamp: 12.5, start_x: 5, start_y: 4, end_x: 6, end_y: 4,
      distance_metres: 1, speed_kmh: 7.2, above_sprint_threshold: false, merged_intervals: 1 },
    { track_id: 3, segment_id: 1, start_frame: 5, end_frame: 10, start_timestamp: 12.5, end_timestamp: 13, start_x: 6, start_y: 4, end_x: 10, end_y: 4,
      distance_metres: 4, speed_kmh: 28.8, above_sprint_threshold: true, merged_intervals: 1 },
    { track_id: 3, segment_id: 2, start_frame: 40, end_frame: 50, start_timestamp: 15.5, end_timestamp: 16.5, start_x: 20, start_y: 15, end_x: 24, end_y: 15,
      distance_metres: 4, speed_kmh: 14.4, above_sprint_threshold: false, merged_intervals: 2 },
  ],
}
export const linkable: LinkablePlayer[] = [
  { player_id: 21, player_name: 'Ava North', teams: ['team_a'], shirt_number: 9 },
  { player_id: 22, player_name: 'Bo South', teams: ['team_b'], shirt_number: null },
]
export const linkedPlayers: LinkedPlayers = {
  match_id: 1, video_id: 2, job_id: 11, trajectory_job_id: 10, video_duration_seconds: 300,
  items: [{
    player_id: 21, player_name: 'Ava North', teams: ['team_a'], shirt_number: 9, track_ids: [3, 17], analyzed_track_ids: [3, 17],
    active_duration_seconds: 90, total_distance_metres: 412.5, average_speed_kmh: 16.5, max_speed_kmh: 31.2, peak_speed_kmh: 27.4,
    sprint_count: 2, sprint_distance_metres: 38, sprint_eligible_tracks: 1, first_timestamp: 4, last_timestamp: 280,
    video_duration_seconds: 300, observed_coverage_percent: 30, coverage_warning: null, simultaneous_track_pairs: [[3, 17]],
  }],
}
export const playerHeatmap: PlayerHeatmap = {
  video_duration_seconds: 300, observed_coverage_percent: 30, coverage_warning: null,
  match_id: 1, video_id: 2, job_id: 11, trajectory_job_id: 10, player_id: 21, player_name: 'Ava North', track_ids: [3, 17],
  pitch_length_metres: 40, pitch_width_metres: 20, bins_x: 4, bins_y: 4, method: 'interval_start_time_weighted', total_occupancy_seconds: 90,
  cells: [{ x_bin: 0, y_bin: 0, x_min: 0, x_max: 10, y_min: 0, y_max: 5, occupancy_seconds: 90, occupancy_fraction: 1 }],
}
export const tactics: TeamAnalytics = { match_id: 1, video_id: 2, job_id: 12,
  summary: { source_rows: 18, usable_rows: 16, rejected_rows: 2, assigned_rows: 14, unknown_rows: 2, observed_frames: 4,
    trajectory_job_id: 10, trajectory_attempt: 0, pitch_length_metres: 40, pitch_width_metres: 20, min_players_per_team: 2,
    aggregation: 'per_valid_snapshot', snapshot_method: 'usable_positions_by_frame', artifact_format: 'csv_bundle' },
  teams: [
    { team: 'team_a', valid_snapshots: 3, insufficient_snapshots: 1, avg_visible_players: 3, avg_centroid_x: 14.25, avg_centroid_y: 8.5,
      avg_width_metres: 9.2, avg_depth_metres: 16.8, avg_compactness_radius_metres: 6.4, avg_pairwise_distance_metres: 10.8,
      hull_snapshots: 2, avg_convex_hull_area_m2: 50.5, avg_bounding_box_area_m2: 154.56, both_teams_valid_snapshots: 3,
      avg_centroid_distance_to_opponent_metres: 9.5 },
    { team: 'team_b', valid_snapshots: 4, insufficient_snapshots: 0, avg_visible_players: 2.5, avg_centroid_x: 25.5, avg_centroid_y: 12.25,
      avg_width_metres: 5.6, avg_depth_metres: 11.2, avg_compactness_radius_metres: 4.3, avg_pairwise_distance_metres: 8.6,
      hull_snapshots: 0, avg_convex_hull_area_m2: null, avg_bounding_box_area_m2: 62.72, both_teams_valid_snapshots: 3,
      avg_centroid_distance_to_opponent_metres: 9.5 },
  ],
}
export const snapshot: TeamSnapshot = { frame_number: 0, timestamp_seconds: 0, team: 'team_a', visible_players: 3,
  sufficient_players: true, centroid_x: 14.25, centroid_y: 8.5, width_metres: 9.2, depth_metres: 16.8,
  compactness_radius_metres: 6.4, mean_pairwise_distance_metres: 10.8, convex_hull_area_m2: 50.5,
  bounding_box_area_m2: 154.56, centroid_distance_to_opponent_metres: 9.5 }
export const seriesA: TeamSnapshot[] = [snapshot,
  { frame_number: 30, timestamp_seconds: 1, team: 'team_a', visible_players: 1, sufficient_players: false,
    centroid_x: null, centroid_y: null, width_metres: null, depth_metres: null, compactness_radius_metres: null,
    mean_pairwise_distance_metres: null, convex_hull_area_m2: null, bounding_box_area_m2: null, centroid_distance_to_opponent_metres: null },
  { ...snapshot, frame_number: 60, timestamp_seconds: 2, width_metres: 12.8 },
  { ...snapshot, frame_number: 90, timestamp_seconds: 3, width_metres: 10.6 },
]
export const seriesB: TeamSnapshot[] = seriesA.map((row) => ({ ...snapshot, team: 'team_b', frame_number: row.frame_number,
  timestamp_seconds: row.timestamp_seconds, width_metres: 5.6, depth_metres: 11.2, centroid_x: 25.5, centroid_y: 12.25 }))
export const trajectories: TrajectoryResult = { job_id: 10, job_updated_at: date, status: 'completed', video_id: 2,
  source_rows: 18, usable_rows: 16, rejected_rows: 2, unique_tracks: 2, segments: 3, pitch_length_metres: 40, pitch_width_metres: 20,
  outside_pitch_rows: 1, jump_outlier_rows: 1, invalid_temporal_rows: 0, interpolated_rows: 0, smoothed_rows: 0,
  first_frame: 0, last_frame: 2400, coordinate_job_id: 9, coordinate_attempt: 0, max_plausible_speed_mps: 12,
  max_gap_seconds: 2, smoothing_window: 3, smoothing_max_shift_metres: 0.5,
  interpolation_policy: 'none_preserve_gaps', method: 'neighbor_filter_time_residual_median_v1', coordinate_unit: 'metres', artifact_format: 'csv' }
// Experimental ball and event results: 102 of 150 sampled frames located (68 %).
export const ball: BallResult = { match_id: 1, video_id: 2, job_id: 14, summary: {
  processed_frames: 150, decoded_frames: 300, frame_stride: 2, frame_width: 1920, frame_height: 1080, candidate_frames: 110, total_candidates: 160,
  detected_frames: 96, interpolated_frames: 6, missing_frames: 48, segments: 5, mapped_frames: 100, inside_frames: 97, timestamp_fallback_frames: 0,
  coverage: 0.68, tiles_per_frame: 1, model: 'yolo11n.pt', device: 'cpu', inference_image_size: 1280, confidence_threshold: 0.1,
  max_candidates_per_frame: 5, max_speed_px_per_second: 1920, jitter_px: 10, max_gap_seconds: 1, restart_penalty: 2, min_segment_detections: 3,
  calibration_id: 1, calibration_updated_at: date, pitch_length_metres: 40, pitch_width_metres: 20, boundary_tolerance_metres: 1,
  ground_assumption: 'ball_on_ground', validation: 'experimental', artifact_format: 'csv_bundle' } }
export const events: EventsResult = { match_id: 1, video_id: 2, job_id: 15, summary: {
  ball_job_id: 14, ball_attempt: 0, trajectory_job_id: 10, trajectory_attempt: 0, analysed_frames: 150, no_ball_frames: 48, out_of_play_frames: 2,
  unsynced_frames: 0, loose_frames: 40, contested_frames: 5, unattributed_frames: 5, controlled_frames: 50, spells: 6, passes: 2, turnovers: 2, shots: 1,
  analysed_seconds: 12, attributed_seconds: 9, possession_coverage: 0.75, control_radius_metres: 2, contest_margin_metres: 0.5, min_control_frames: 2,
  max_spell_gap_seconds: 1, max_link_seconds: 5, min_pass_distance_metres: 3, shot_min_speed_mps: 15, shot_max_distance_metres: 30,
  shot_window_seconds: 0.5, goal_margin_metres: 2, sync_tolerance_seconds: 0.1, pitch_length_metres: 40, pitch_width_metres: 20,
  validation: 'experimental_unvalidated', artifact_format: 'csv_bundle' },
  teams: [
    { team: 'team_a', spells: 4, control_seconds: 2.4, possession_seconds: 6, possession_share: 6 / 9, passes: 2, turnovers_lost: 1, turnovers_won: 1, shots: 1 },
    { team: 'team_b', spells: 2, control_seconds: 1.6, possession_seconds: 3, possession_share: 3 / 9, passes: 0, turnovers_lost: 1, turnovers_won: 1, shots: 0 },
  ] }
const event: MatchEvent = { event_id: 0, event_type: 'pass', team: 'team_a', from_track_id: 3, to_track_id: 5, to_team: 'team_a',
  start_frame: 10, end_frame: 20, start_seconds: 0.4, end_seconds: 0.8, start_x: 10, start_y: 10, end_x: 20, end_y: 12,
  distance_metres: 10.2, ball_observed_share: 0.8, ball_speed_mps: null, target_goal: null, goal_distance_metres: null }
export const eventItems: MatchEvent[] = [event,
  { ...event, event_id: 1, event_type: 'turnover', from_track_id: 5, to_track_id: 17, to_team: 'team_b', start_frame: 40, end_frame: 50,
    start_seconds: 1.6, end_seconds: 2, distance_metres: 4.5, ball_observed_share: 1 },
  { ...event, event_id: 2, event_type: 'shot', to_track_id: null, to_team: null, start_frame: 250, end_frame: 262, start_seconds: 65.43,
    end_seconds: 65.9, start_x: 30, end_x: 38, end_y: 10, distance_metres: 8, ball_observed_share: 1, ball_speed_mps: 18.3, target_goal: 'x_max',
    goal_distance_metres: 10 }]
