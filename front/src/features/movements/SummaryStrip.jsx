import { Layers } from 'lucide-react'
import { Badge, Card, Skeleton } from '../../components'
import { getTransactionTypeLabel } from '../../lib/transactions'

export function SummaryStrip({ summary, isLoading = false }) {
  if (isLoading && !summary) {
    return <Skeleton className="h-16 w-full" />
  }

  if (!summary) return null

  const typeEntries = Object.entries(summary.counts_by_transaction_type || {})

  return (
    <Card className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-accent-soft)] text-[var(--color-accent)]">
          <Layers size={18} aria-hidden="true" />
        </div>
        <div>
          <p className="text-xs font-medium text-[var(--color-text-muted)]">
            Movimientos registrados
          </p>
          <p className="text-2xl font-semibold tabular-nums text-[var(--color-text)]">
            {summary.total_transactions}
          </p>
        </div>
      </div>

      {typeEntries.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          {typeEntries.map(([typeKey, count]) => (
            <Badge key={typeKey} tone="neutral">
              {getTransactionTypeLabel(typeKey)}: {count}
            </Badge>
          ))}
        </div>
      ) : null}
    </Card>
  )
}
