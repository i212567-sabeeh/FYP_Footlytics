// Public Phase 8/10/11/12 contracts. Track IDs are not roster-player identities.
export type TacticalTeam = 'team_a' | 'team_b'
export type TrackTeam = TacticalTeam | 'unknown'
export const TEAM_LABELS: Record<TrackTeam, string> = { team_a: 'Team A', team_b: 'Team B', unknown: 'Unknown' }

export interface TeamAssignment {
  match_id: number
  tracking_job_id: number
  track_id: number
  automatic_team: TrackTeam
  automatic_confidence: number
  classification_mode?: 'automatic' | 'user_seeded'
  classification_provenance?: { prototype_set_id: number | null; sample_ids: string[]; sample_count: number; margin: number | null; rejection_reason: string | null } | null
  manual_team: TrackTeam | null
  effective_team: TrackTeam
  updated_by_user_id: number | null
  created_at: string
  updated_at: string
  /** The squad player staff linked to this track, if any. */
  player_id?: number | null
  player_name?: string | null
}

export interface ObservationCoverage {
  video_duration_seconds: number | null
  observed_coverage_percent: number | null
  coverage_warning: string | null
}

/** An active player in Team A's or Team B's active squad for the match. */
export interface LinkablePlayer {
  player_id: number
  player_name: string
  teams: TrackTeam[]
  shirt_number: number | null
}

/** Totals over the tracks staff linked to one player; never full-match statistics. */
export interface LinkedPlayer extends LinkablePlayer, ObservationCoverage {
  track_ids: number[]
  analyzed_track_ids: number[]
  active_duration_seconds: number
  total_distance_metres: number
  average_speed_kmh: number | null
  max_speed_kmh: number | null
  peak_speed_kmh: number | null
  sprint_count: number
  sprint_distance_metres: number
  sprint_eligible_tracks: number
  first_timestamp: number | null
  last_timestamp: number | null
  simultaneous_track_pairs: [number, number][]
}

export interface LinkedPlayers {
  match_id: number
  video_id: number
  job_id: number
  trajectory_job_id: number
  video_duration_seconds: number | null
  items: LinkedPlayer[]
}

interface LinkedPlayerResult extends ObservationCoverage {
  match_id: number
  video_id: number
  job_id: number
  trajectory_job_id: number
  player_id: number
  player_name: string
  track_ids: number[]
  pitch_length_metres: number
  pitch_width_metres: number
}

export interface PlayerHeatmap extends LinkedPlayerResult {
  bins_x: number
  bins_y: number
  method: 'interval_start_time_weighted'
  total_occupancy_seconds: number
  cells: Omit<HeatmapCell, 'track_id'>[]
}

export interface PlayerPath extends LinkedPlayerResult {
  sprint_speed_threshold_mps: number
  measured_interval_count: number
  total_distance_metres: number
  active_duration_seconds: number
  method: 'measured_intervals_v1'
  intervals: PathInterval[]
}

export interface PlayerAnalytics extends ObservationCoverage {
  match_id: number
  video_id: number
  job_id: number
  trajectory_job_id: number
  track_id: number
  first_frame: number | null
  last_frame: number | null
  first_timestamp: number | null
  last_timestamp: number | null
  segment_count: number
  usable_observation_count: number
  valid_interval_count: number
  excluded_interval_count: number
  active_duration_seconds: number
  total_distance_metres: number
  average_speed_mps: number | null
  average_speed_kmh: number | null
  max_speed_mps: number | null
  max_speed_kmh: number | null
  sprint_count: number
  sprint_distance_metres: number
  sprint_duration_seconds: number
  /** Minimum duration of one movement measurement; 0 means every consecutive observation. */
  speed_window_seconds?: number
  /** Highest mean speed over the saved peak window of continuous measurement;
   * null when no run was that long. Absent/null in results saved before it. */
  peak_speed_mps?: number | null
  peak_speed_kmh?: number | null
  /** Longest continuous measured run (s). */
  longest_continuous_seconds?: number | null
  /** false: too little continuous observation to decide whether a sprint occurred. */
  sprint_eligible?: boolean | null
}

/** How much of the video the current CV tracks observe (Track IDs are fragments). */
export interface TrackCoverageSummary {
  match_id: number
  video_id: number
  job_id: number
  video_duration_seconds: number | null
  track_count: number
  measured_track_count: number
  total_observed_seconds: number
  mean_simultaneous_tracks: number | null
  median_observed_seconds: number | null
  p90_observed_seconds: number | null
  longest_observed_seconds: number | null
  short_fragment_seconds: number
  short_fragment_count: number
  short_fragment_percent: number | null
  sprint_eligible_tracks: number | null
  speed_window_seconds: number
  peak_speed_window_seconds: number | null
  sprint_speed_threshold_mps: number
  sprint_min_duration_seconds: number
  sprint_method: 'consecutive_windows_v1' | 'sustained_window_mean_v1'
  warning: string
}

export interface HeatmapCell {
  track_id: number
  x_bin: number
  y_bin: number
  x_min: number
  x_max: number
  y_min: number
  y_max: number
  occupancy_seconds: number
  occupancy_fraction: number
}

export interface TrackHeatmap extends ObservationCoverage {
  match_id: number
  video_id: number
  job_id: number
  trajectory_job_id: number
  track_id: number
  pitch_length_metres: number
  pitch_width_metres: number
  bins_x: number
  bins_y: number
  method: 'interval_start_time_weighted'
  total_occupancy_seconds: number
  cells: HeatmapCell[]
}

/** One measured movement window (or connected windows merged for display). */
export interface PathInterval {
  track_id: number
  segment_id: number
  start_frame: number
  end_frame: number
  start_timestamp: number
  end_timestamp: number
  start_x: number
  start_y: number
  end_x: number
  end_y: number
  distance_metres: number
  speed_kmh: number
  above_sprint_threshold: boolean
  merged_intervals: number
}

export interface TrackPath extends ObservationCoverage {
  match_id: number
  video_id: number
  job_id: number
  trajectory_job_id: number
  track_id: number
  pitch_length_metres: number
  pitch_width_metres: number
  sprint_speed_threshold_mps: number
  measured_interval_count: number
  total_distance_metres: number
  active_duration_seconds: number
  method: 'measured_intervals_v1'
  intervals: PathInterval[]
}

export interface TeamTacticalSummary {
  team: TacticalTeam
  valid_snapshots: number
  insufficient_snapshots: number
  avg_visible_players: number | null
  avg_centroid_x: number | null
  avg_centroid_y: number | null
  avg_width_metres: number | null
  avg_depth_metres: number | null
  avg_compactness_radius_metres: number | null
  avg_pairwise_distance_metres: number | null
  hull_snapshots: number
  avg_convex_hull_area_m2: number | null
  avg_bounding_box_area_m2: number | null
  both_teams_valid_snapshots: number
  avg_centroid_distance_to_opponent_metres: number | null
}

export interface TeamSnapshot {
  frame_number: number
  timestamp_seconds: number
  team: TacticalTeam
  visible_players: number
  sufficient_players: boolean
  centroid_x: number | null
  centroid_y: number | null
  width_metres: number | null
  depth_metres: number | null
  compactness_radius_metres: number | null
  mean_pairwise_distance_metres: number | null
  convex_hull_area_m2: number | null
  bounding_box_area_m2: number | null
  centroid_distance_to_opponent_metres: number | null
}

export interface TeamAnalytics {
  match_id: number
  video_id: number
  job_id: number
  summary: {
    source_rows: number
    usable_rows: number
    rejected_rows: number
    assigned_rows: number
    unknown_rows: number
    observed_frames: number
    trajectory_job_id: number
    trajectory_attempt: number
    pitch_length_metres: number
    pitch_width_metres: number
    min_players_per_team: number
    aggregation: 'per_valid_snapshot'
    snapshot_method: 'usable_positions_by_frame'
    artifact_format: 'csv_bundle'
  }
  teams: TeamTacticalSummary[]
}

export interface TrajectoryResult {
  job_id: number
  job_updated_at: string
  status: 'completed' | 'completed_with_warnings'
  video_id: number
  source_rows: number
  usable_rows: number
  rejected_rows: number
  outside_pitch_rows: number
  jump_outlier_rows: number
  invalid_temporal_rows: number
  interpolated_rows: 0
  smoothed_rows: number
  unique_tracks: number
  segments: number
  first_frame: number | null
  last_frame: number | null
  coordinate_job_id: number
  coordinate_attempt: number
  pitch_length_metres: number
  pitch_width_metres: number
  max_plausible_speed_mps: number
  max_gap_seconds: number
  smoothing_window: number
  smoothing_max_shift_metres: number
  interpolation_policy: 'none_preserve_gaps'
  method: 'neighbor_filter_time_residual_median_v1'
  coordinate_unit: 'metres'
  artifact_format: 'csv'
}

// Experimental Phase 16/17 contracts. The ball is assumed on the ground when
// mapped to the pitch; events are unvalidated heuristics over that track.
export interface BallSummary {
  processed_frames: number
  decoded_frames: number
  frame_stride: number
  frame_width: number
  frame_height: number
  candidate_frames: number
  total_candidates: number
  detected_frames: number
  interpolated_frames: number
  missing_frames: number
  segments: number
  mapped_frames: number
  inside_frames: number
  timestamp_fallback_frames: number
  coverage: number
  tiles_per_frame: number
  model: string
  device: string
  inference_image_size: number
  confidence_threshold: number
  max_candidates_per_frame: number
  max_speed_px_per_second: number
  jitter_px: number
  max_gap_seconds: number
  restart_penalty: number
  min_segment_detections: number
  calibration_id: number
  calibration_updated_at: string
  pitch_length_metres: number
  pitch_width_metres: number
  boundary_tolerance_metres: number
  /** Candidates left out where something stayed in one place for
   * stationary_seconds; absent or null in results saved before that filter. */
  stationary_seconds?: number | null
  stationary_candidates?: number | null
  ground_assumption: 'ball_on_ground'
  validation: 'experimental'
  artifact_format: 'csv_bundle'
}

export interface BallResult {
  match_id: number
  video_id: number
  job_id: number
  summary: BallSummary
}

export type MatchEventType = 'pass' | 'turnover' | 'shot'

export interface MatchEvent {
  event_id: number
  event_type: MatchEventType
  /** The passer's, shooter's or losing team. */
  team: TacticalTeam
  from_track_id: number
  /** Receiver (pass) or winner (turnover); null for shots. */
  to_track_id: number | null
  to_team: TacticalTeam | null
  start_frame: number
  end_frame: number
  start_seconds: number
  end_seconds: number
  start_x: number
  start_y: number
  end_x: number
  end_y: number
  distance_metres: number
  /** Share of the sampled frames in between that had a ball position. */
  ball_observed_share: number
  ball_speed_mps: number | null
  target_goal: 'x_min' | 'x_max' | null
  goal_distance_metres: number | null
}

export interface TeamEvents {
  team: TacticalTeam
  spells: number
  control_seconds: number
  possession_seconds: number
  /** Of the attributed time; null when no time was attributed. */
  possession_share: number | null
  passes: number
  turnovers_lost: number
  turnovers_won: number
  shots: number
}

export interface EventSummary {
  ball_job_id: number
  ball_attempt: number
  trajectory_job_id: number
  trajectory_attempt: number
  analysed_frames: number
  no_ball_frames: number
  out_of_play_frames: number
  unsynced_frames: number
  loose_frames: number
  contested_frames: number
  unattributed_frames: number
  controlled_frames: number
  spells: number
  passes: number
  turnovers: number
  shots: number
  analysed_seconds: number
  attributed_seconds: number
  possession_coverage: number
  control_radius_metres: number
  contest_margin_metres: number
  min_control_frames: number
  max_spell_gap_seconds: number
  max_link_seconds: number
  min_pass_distance_metres: number
  shot_min_speed_mps: number
  shot_max_distance_metres: number
  shot_window_seconds: number
  goal_margin_metres: number
  sync_tolerance_seconds: number
  pitch_length_metres: number
  pitch_width_metres: number
  validation: 'experimental_unvalidated'
  artifact_format: 'csv_bundle'
}

export interface EventsResult {
  match_id: number
  video_id: number
  job_id: number
  summary: EventSummary
  teams: TeamEvents[]
}
