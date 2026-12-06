import type { Point } from './types'

export interface Landmark { name: string; point: Point }

/** A pitch click this close (in metres) to a standard landmark takes its exact value. */
export const SNAP_TOLERANCE_METRES = 1.5

// IFAB Law 1 distances in metres.
const PENALTY_MARK = 11
const CENTRE_RADIUS = 9.15
const AREAS = [['penalty area', { depth: 16.5, half: 20.16 }], ['goal area', { depth: 5.5, half: 9.16 }]] as const

/**
 * Standard pitch landmarks in exact metres: X along the length, Y along the width,
 * origin at the top-left corner. Every format has the corners, the halfway-line
 * ends and the centre spot; 11v11 adds each IFAB marking that fits inside the pitch.
 * Exact corners also let the backend recognise the playing area.
 */
export function pitchLandmarks(length: number, width: number, format: string): Landmark[] {
  const midX = length / 2, midY = width / 2
  const marks: Landmark[] = [
    { name: 'top-left corner', point: { x: 0, y: 0 } },
    { name: 'top-right corner', point: { x: length, y: 0 } },
    { name: 'bottom-right corner', point: { x: length, y: width } },
    { name: 'bottom-left corner', point: { x: 0, y: width } },
    { name: 'top end of halfway line', point: { x: midX, y: 0 } },
    { name: 'bottom end of halfway line', point: { x: midX, y: width } },
    { name: 'centre spot', point: { x: midX, y: midY } },
  ]
  if (format !== '11v11') return marks
  // A marking fits when it stays in its own half and inside the touchlines.
  if (2 * PENALTY_MARK < length) {
    marks.push({ name: 'left penalty mark', point: { x: PENALTY_MARK, y: midY } },
      { name: 'right penalty mark', point: { x: length - PENALTY_MARK, y: midY } })
  }
  if (2 * CENTRE_RADIUS < width) {
    marks.push({ name: 'centre circle, top of halfway line', point: { x: midX, y: midY - CENTRE_RADIUS } },
      { name: 'centre circle, bottom of halfway line', point: { x: midX, y: midY + CENTRE_RADIUS } })
  }
  for (const [area, { depth, half }] of AREAS) {
    if (2 * depth >= length || 2 * half >= width) continue
    for (const [side, goalLine, edge] of [['left', 0, depth], ['right', length, length - depth]] as const) {
      for (const [end, y] of [['top', midY - half], ['bottom', midY + half]] as const) {
        marks.push({ name: `${side} ${area}, ${end} corner`, point: { x: edge, y } },
          { name: `${side} ${area}, ${end} goal-line end`, point: { x: goalLine, y } })
      }
    }
  }
  return marks
}

/** The nearest landmark within the tolerance, with its exact point; otherwise the click stays free. */
export function snapToLandmark(point: Point, landmarks: readonly Landmark[], tolerance = SNAP_TOLERANCE_METRES): { point: Point; landmark: Landmark | null } {
  let best: Landmark | null = null, bestDistance = Infinity
  for (const landmark of landmarks) {
    const distance = Math.hypot(landmark.point.x - point.x, landmark.point.y - point.y)
    if (distance <= tolerance && distance < bestDistance) { best = landmark; bestDistance = distance }
  }
  return best ? { point: { ...best.point }, landmark: best } : { point, landmark: null }
}
