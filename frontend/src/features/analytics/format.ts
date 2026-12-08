export function metric(value: number | null | undefined, unit = '', digits = 1): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? 'Unavailable' : `${value.toLocaleString('en-GB', { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit ? `${unit === '%' ? '' : ' '}${unit}` : ''}`
}
export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'Unavailable'
  const rounded = Math.round(seconds)
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, '0')}`
}
/** Distance and sprint totals exist only when at least one movement window was measured;
 * the API's zero for an unmeasured track must not read as a measured zero. */
export function movement(value: number, row: { valid_interval_count: number }): number | null {
  return row.valid_interval_count > 0 ? value : null
}
/** How the saved result measured its raw maximum; nothing for results without the field. */
export function speedBasis(window: number | undefined): string | undefined {
  if (window === undefined || !Number.isFinite(window)) return undefined
  return window > 0
    ? `Fastest single movement window of at least ${window} s. Raw: one jumpy foot point can inflate it.`
    : 'Fastest interval between consecutive observations. Raw: one jumpy foot point can inflate it.'
}
/** How the sustained peak was measured, or why it is missing. */
export function peakBasis(window: number | null | undefined): string {
  return window
    ? `Highest mean speed over at least ${window} s of continuous measured movement.`
    : 'Not calculated for this saved result. Regenerate track analytics to calculate it.'
}
/** Sprint count text that never presents an undecidable track as zero sprints. */
export function sprintText(row: { valid_interval_count: number; sprint_count: number; sprint_eligible?: boolean | null }): string {
  if (!row.valid_interval_count) return 'Unavailable'
  if (row.sprint_eligible === false) return 'Insufficient coverage'
  return String(row.sprint_count)
}
/** A squad player as staff know them: shirt number first when there is one. */
export function playerLabel(player: { shirt_number: number | null; player_name: string }): string {
  return `${player.shirt_number ? `#${player.shirt_number} ` : ''}${player.player_name}`
}
