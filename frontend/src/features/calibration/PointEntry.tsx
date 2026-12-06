import { useState, type FormEvent } from 'react'
import { ErrorMessage, Field } from '../football/ui'
import type { Point } from './types'

/**
 * Keyboard-accessible numeric entry for one landmark. It feeds the same
 * pending-pair flow as a click; values are used exactly as typed.
 */
export function PointEntry({ surface, unit, maxX, maxY, canUse, onUse }: {
  surface: 'Image' | 'Pitch'; unit: 'px' | 'm'; maxX: number; maxY: number; canUse: boolean; onUse: (point: Point) => void
}) {
  const [x, setX] = useState('')
  const [y, setY] = useState('')
  const [error, setError] = useState<Error | null>(null)
  const name = surface.toLowerCase()

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!canUse) return
    const point = { x: x.trim() ? Number(x) : NaN, y: y.trim() ? Number(y) : NaN }
    // NaN fails every comparison, so blank or non-numeric input is rejected too.
    if (!(point.x >= 0 && point.x <= maxX && point.y >= 0 && point.y <= maxY)) {
      setError(new Error(`Enter ${name} x from 0 to ${maxX} and y from 0 to ${maxY} ${unit}.`))
      return
    }
    setError(null); setX(''); setY('')
    onUse(point)
  }

  return <form className="mt-4" aria-label={`Enter ${name} point`} noValidate onSubmit={submit}>
    <div className="flex flex-wrap items-end gap-2">
      <div className="w-32"><Field label={`${surface} x (${unit})`}><input type="number" min="0" max={maxX} step="any" className="field-input py-2" value={x}
        onChange={(event) => { setX(event.target.value); setError(null) }} /></Field></div>
      <div className="w-32"><Field label={`${surface} y (${unit})`}><input type="number" min="0" max={maxY} step="any" className="field-input py-2" value={y}
        onChange={(event) => { setY(event.target.value); setError(null) }} /></Field></div>
      <button type="submit" className="button-secondary" disabled={!canUse}>Use {name} point</button>
    </div>
    <ErrorMessage error={error} />
  </form>
}
