import { formatMoney } from '../lib/money'

export function MoneyText({ amount, currency = 'USD', direction = null, className = '' }) {
  let colorClass = 'text-[var(--color-text)]'
  if (direction === 'INFLOW') {
    colorClass = 'text-[var(--color-inflow)]'
  } else if (direction === 'OUTFLOW') {
    colorClass = 'text-[var(--color-outflow)]'
  }

  return (
    <span className={`font-semibold tabular-nums ${colorClass} ${className}`}>
      {formatMoney(amount, currency)}
    </span>
  )
}
