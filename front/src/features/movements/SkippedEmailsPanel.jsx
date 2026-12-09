import { ChevronLeft, ChevronRight, MailX } from 'lucide-react'
import { useState } from 'react'
import { Badge, Button, Card, EmptyState, ErrorState, Skeleton } from '../../components'
import { useSkippedEmails } from '../../hooks/useTransactions'
import { formatIsoDateTime } from '../../lib/transactions'

const PAGE_LIMIT = 20

export function SkippedEmailsPanel({ labelId = '' }) {
  const [offset, setOffset] = useState(0)
  const { data, isLoading, error, refetch } = useSkippedEmails({
    label_id: labelId || undefined,
    limit: PAGE_LIMIT,
    offset,
  })

  if (isLoading && !data) {
    return (
      <Card className="space-y-3 p-5">
        <Skeleton className="h-12 w-full" />
        <Skeleton className="h-12 w-full" />
      </Card>
    )
  }

  if (error) {
    return (
      <ErrorState
        title="No se pudieron consultar los correos omitidos"
        message={error.message}
        onRetry={() => refetch()}
      />
    )
  }

  const items = data?.items || []
  const total = data?.total || 0

  if (items.length === 0) {
    return (
      <EmptyState
        icon={MailX}
        title="Sin correos omitidos o no transaccionales"
        description="Todos los correos sincronizados en esta seleccion generaron movimientos o aun no hay registros omitidos."
      />
    )
  }

  return (
    <Card className="overflow-hidden p-0">
      <div className="divide-y divide-[var(--color-border)]">
        {items.map((item) => (
          <div key={`${item.email_id}-${item.label_id}`} className="space-y-1.5 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-[var(--color-text)]">
                  {item.subject || '(Sin asunto)'}
                </p>
                <p className="truncate text-xs text-[var(--color-text-muted)]">
                  De: {item.sender} · {item.label_name || item.label_id} ·{' '}
                  {formatIsoDateTime(item.email_date_iso)}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={item.is_transactional ? 'warning' : 'neutral'}>
                  {item.notification_type}
                </Badge>
                <Badge tone="neutral">{item.parse_status}</Badge>
              </div>
            </div>
            {item.snippet ? (
              <p className="text-xs text-[var(--color-text-muted)]">{item.snippet}</p>
            ) : null}
            {item.parse_errors?.length ? (
              <p className="text-xs text-[var(--color-outflow)]">
                Detalle: {item.parse_errors.join(' | ')}
              </p>
            ) : null}
          </div>
        ))}
      </div>

      <div className="flex flex-col items-center justify-between gap-2 border-t border-[var(--color-border)] bg-[var(--color-surface-muted)]/50 px-4 py-3 sm:flex-row">
        <p className="text-xs text-[var(--color-text-muted)] tabular-nums">
          Mostrando {offset + 1}–{offset + items.length} de {total} correos omitidos
        </p>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            disabled={offset <= 0}
            onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
          >
            <ChevronLeft size={15} aria-hidden="true" />
            Anterior
          </Button>
          <Button
            variant="secondary"
            disabled={!data?.has_more}
            onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
          >
            Siguiente
            <ChevronRight size={15} aria-hidden="true" />
          </Button>
        </div>
      </div>
    </Card>
  )
}
