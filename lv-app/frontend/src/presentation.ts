const decimals = {minimumFractionDigits: 5, maximumFractionDigits: 5, useGrouping: false} as const
const fixed = new Intl.NumberFormat('en-US', decimals)
const scientific = new Intl.NumberFormat('en-US', {...decimals, notation: 'scientific'})
const zero = fixed.format(0)

export function formatContinuous(value: number): string {
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return zero
  // Intl rounds the decimal representation, with halfway values away from zero.
  const formatted = fixed.format(value)
  return formatted === zero || formatted === `-${zero}` ? scientific.format(value).toLowerCase() : formatted
}
