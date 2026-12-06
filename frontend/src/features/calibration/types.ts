export interface Point { x: number; y: number }
/** `landmark` names the standard landmark a pitch click snapped to, if any. */
export interface PointPair { image: Point; pitch: Point; landmark?: string }

export interface CalibrationWrite {
  video_id: number
  source_timestamp_seconds: number
  image_points: Point[]
  pitch_points: Point[]
}

export interface PitchCalibration extends CalibrationWrite {
  id: number
  match_id: number
  source_frame_number: number
  image_width: number
  image_height: number
  pitch_length_metres: number
  pitch_width_metres: number
  homography_matrix: number[][]
  /** Mean fit residual on the fitted landmarks (m); not an accuracy measurement. */
  reprojection_error: number
  created_by_user_id: number
  created_at: string
  updated_at: string
  /** Absent from older API responses. */
  quality?: CalibrationQuality | null
}

/** What this calibration's own landmarks can and cannot say about accuracy. */
export interface CalibrationQuality {
  fit_point_count: number
  fit_residual_metres: number
  fit_residual_basis: 'exact_four_point_fit' | 'fit_landmarks'
  validation_method: 'none' | 'leave_one_out'
  validation_point_count: number
  validation_mean_error_metres: number | null
  validation_max_error_metres: number | null
  note: string
}

export interface CalibrationFrameData {
  blob: Blob
  videoId: number
  frameNumber: number
  timestamp: number
  width: number
  height: number
}
