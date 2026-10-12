import { Gauge } from 'lucide-react'
import type { PitchCalibration } from './types'

/** Honest calibration evidence: a fit residual is never presented as accuracy. */
export function CalibrationQuality({ calibration, dirty }: { calibration: PitchCalibration | null; dirty: boolean }) {
  const quality = calibration?.quality ?? null
  const exact = quality ? quality.fit_residual_basis === 'exact_four_point_fit' : calibration?.image_points.length === 4
  const mean = quality?.validation_mean_error_metres ?? null
  const max = quality?.validation_max_error_metres ?? null
  return <section className="panel mt-6 min-w-0" aria-labelledby="quality-heading">
    <h2 id="quality-heading" className="flex items-center gap-2 text-xl font-semibold"><Gauge aria-hidden="true" className="size-5 text-emerald-300" />Saved calibration quality</h2>
    {calibration ? <>
      <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
        <div className="min-w-0 rounded-lg border border-line bg-canvas/40 px-3 py-2">
          <dt className="text-xs text-slate-400">{`Fit residual (${calibration.image_points.length} selected landmarks)`}</dt>
          <dd className="mt-0.5 font-semibold tabular-nums text-slate-100">{`${calibration.reprojection_error.toFixed(2)} m`}</dd>
          <dd className="mt-1 text-xs text-slate-400">{exact
            ? 'Exact four-point fit: about 0 m by construction, not positional accuracy.'
            : 'Measured on the landmarks used for fitting; not an independent accuracy check.'}</dd>
        </div>
        <div className="min-w-0 rounded-lg border border-line bg-canvas/40 px-3 py-2">
          <dt className="text-xs text-slate-400">Leave-one-out landmark consistency</dt>
          {quality?.validation_method === 'leave_one_out' && mean !== null && max !== null ? <>
            <dd className="mt-0.5 font-semibold tabular-nums text-slate-100">{`Mean ${mean.toFixed(2)} m · max ${max.toFixed(2)} m`}</dd>
            <dd className="mt-1 text-xs text-slate-400">{`Each of ${quality.validation_point_count} landmarks predicted by a fit without it. An internal consistency check, not ground-truth player accuracy.`}</dd>
          </> : <>
            <dd className="mt-0.5 font-semibold text-amber-200">Not independently validated</dd>
            <dd className="mt-1 text-xs text-slate-400">{exact
              ? 'Add at least one more well-spread landmark (five or more in total) to measure consistency.'
              : 'Consistency could not be measured for these landmarks.'}</dd>
          </>}
        </div>
      </dl>
      {quality?.note && <p className="mt-3 text-sm leading-6 text-slate-300">{quality.note}</p>}
      {dirty && <p className="mt-2 text-sm text-amber-200">These values describe the saved calibration. Save your changes to update them.</p>}
      <dl className="mt-4 grid grid-cols-2 gap-3 text-sm lg:grid-cols-4">
        {[['Landmark pairs', String(calibration.image_points.length)], ['Source frame', `${calibration.source_frame_number} (${calibration.source_timestamp_seconds.toFixed(3)} s)`],
          ['Image size', `${calibration.image_width} × ${calibration.image_height} px`], ['Pitch', `${calibration.pitch_length_metres} × ${calibration.pitch_width_metres} m`]].map(([label, value]) =>
          <div key={label} className="min-w-0 rounded-lg border border-line bg-canvas/40 px-3 py-2"><dt className="text-xs text-slate-400">{label}</dt><dd className="mt-0.5 font-semibold tabular-nums text-slate-100">{value}</dd></div>)}
      </dl>
      <p className="mt-4 text-sm leading-6 text-slate-400">With more than four pairs the backend fits robustly (RANSAC, 0.5 m threshold) and the residual still includes any outliers; four pairs always fit exactly.</p>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-emerald-300">Homography matrix (image pixels → pitch metres)</summary>
        <div className="analytics-scroll mt-2 w-fit"><table className="analytics-table font-mono text-xs"><caption className="sr-only">Saved 3 by 3 homography matrix</caption>
          <tbody>{calibration.homography_matrix.map((row, index) => <tr key={index}>{row.map((value, column) => <td key={column} className="text-right">{value.toPrecision(6)}</td>)}</tr>)}</tbody>
        </table></div>
      </details>
    </> : <p className="mt-3 text-sm text-slate-400">Unavailable until a calibration is saved.</p>}
    <p className="mt-3 text-sm text-slate-400">Calibration assumes a flat pitch and a fixed camera. Camera pan, zoom or cuts require recalibration.</p>
  </section>
}
