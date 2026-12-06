import { describe, expect, it } from 'vitest'
import { pitchLandmarks, snapToLandmark } from './landmarks'

const BASE = ['top-left corner', 'top-right corner', 'bottom-right corner', 'bottom-left corner',
  'top end of halfway line', 'bottom end of halfway line', 'centre spot']

describe('pitch landmarks', () => {
  it('gives every format exact corners, halfway-line ends and the centre spot', () => {
    expect(pitchLandmarks(60, 36, '5v5')).toEqual([
      { name: 'top-left corner', point: { x: 0, y: 0 } }, { name: 'top-right corner', point: { x: 60, y: 0 } },
      { name: 'bottom-right corner', point: { x: 60, y: 36 } }, { name: 'bottom-left corner', point: { x: 0, y: 36 } },
      { name: 'top end of halfway line', point: { x: 30, y: 0 } }, { name: 'bottom end of halfway line', point: { x: 30, y: 36 } },
      { name: 'centre spot', point: { x: 30, y: 18 } },
    ])
  })

  it('adds the standard 11v11 markings at exact distances (X along the length, Y along the width)', () => {
    const marks = new Map(pitchLandmarks(105, 68, '11v11').map(({ name, point }) => [name, point]))
    expect(marks.size).toBe(27)
    expect(marks.get('left penalty mark')).toEqual({ x: 11, y: 34 })
    expect(marks.get('right penalty mark')).toEqual({ x: 94, y: 34 })
    expect(marks.get('centre circle, top of halfway line')).toEqual({ x: 52.5, y: 34 - 9.15 })
    expect(marks.get('centre circle, bottom of halfway line')).toEqual({ x: 52.5, y: 34 + 9.15 })
    expect(marks.get('left penalty area, top corner')).toEqual({ x: 16.5, y: 34 - 20.16 })
    expect(marks.get('right penalty area, bottom corner')).toEqual({ x: 105 - 16.5, y: 34 + 20.16 })
    expect(marks.get('right penalty area, top goal-line end')).toEqual({ x: 105, y: 34 - 20.16 })
    expect(marks.get('left goal area, bottom corner')).toEqual({ x: 5.5, y: 34 + 9.16 })
    expect(marks.get('left goal area, top goal-line end')).toEqual({ x: 0, y: 34 - 9.16 })
    expect(marks.get('right goal area, bottom goal-line end')).toEqual({ x: 105, y: 34 + 9.16 })
  })

  it('keeps only the 11v11 markings that fit inside the configured pitch', () => {
    // 60 × 30: the 40.32 m penalty area is wider than the pitch; the rest fits.
    const names = pitchLandmarks(60, 30, '11v11').map(({ name }) => name)
    expect(names).toContain('left penalty mark')
    expect(names).toContain('right goal area, top corner')
    expect(names).toContain('centre circle, bottom of halfway line')
    expect(names.some((name) => name.includes('penalty area'))).toBe(false)
    // 20 × 15: penalty marks would cross halfway, the circle and both areas do not fit.
    expect(pitchLandmarks(20, 15, '11v11').map(({ name }) => name)).toEqual(BASE)
    expect(pitchLandmarks(105, 68, '5v5').map(({ name }) => name)).toEqual(BASE)
  })

  it('snaps a click within 1.5 m to the nearest landmark using its exact value', () => {
    const marks = pitchLandmarks(105, 68, '11v11')
    expect(snapToLandmark({ x: 1, y: 1.1 }, marks)).toEqual({ point: { x: 0, y: 0 }, landmark: marks[0] })
    expect(snapToLandmark({ x: 104.2, y: 67.1 }, marks).point).toEqual({ x: 105, y: 68 })
    // The penalty mark is nearer than the penalty-area edge.
    expect(snapToLandmark({ x: 11.8, y: 34.4 }, marks).landmark?.name).toBe('left penalty mark')
    expect(snapToLandmark({ x: 0, y: 1.5 }, marks).landmark?.name).toBe('top-left corner')
  })

  it('leaves clicks outside the tolerance free', () => {
    const marks = pitchLandmarks(105, 68, '11v11')
    expect(snapToLandmark({ x: 1.2, y: 1 }, marks)).toEqual({ point: { x: 1.2, y: 1 }, landmark: null })
    expect(snapToLandmark({ x: 30, y: 20 }, marks)).toEqual({ point: { x: 30, y: 20 }, landmark: null })
  })
})
