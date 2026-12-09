import { ChevronLeft, ChevronRight, Eye, Inbox } from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  MoneyText,
  Skeleton,
} from '../../components'
import {
  formatTransactionDate,
  getTransactionCounterpartyLabel,
  getTransactionTypeLabel,
  getTransactionTypeTone,
} from '../../lib/transactions'

const PAGE_SIZE_OPTIONS = [25, 50, 100]

export function MovementsTable({
  data,
  isLoading,
  error,
  onRetry,
  limit,
  offset,
  onPageChange,
  onLimitChange = null,
}) {
  if (isLoading && !data) {
    return (
      <Card className="space-y-3 p-5">
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
      </Card>
    )
  }

  if (error) {
    return (
      <ErrorState
        title="No se pudieron cargar los movimientos"
        message={error.message}
        onRetry={onRetry}
      />
    )
  }

  const items = data?.items || []
  const total = data?.total || 0

  if (items.length === 0) {
    return (
      <EmptyState
        icon={Inbox}
        title="Sin movimientos para mostrar"
        description="Ajusta los filtros o procesa un bloque de correos en Etiquetas y Lotes para visualizar transacciones."
        action={
          <Link
            to="/setup"
            className="inline-flex items-center rounded-[var(--radius-md)] bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white hover:bg-[var(--color-accent-hover)]"
          >
            Ir a Etiquetas y Lotes
          </Link>
        }
      />
    )
  }

  const startIndex = offset + 1
  const endIndex = offset + items.length
  const navIds = items.map((item) => item.id)

  return (
    <Card className="overflow-hidden p-0">
      {/* Vista de tabla en escritorio */}
      <div className="hidden overflow-x-auto md:block">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-[var(--color-border)] bg-[var(--color-surface-muted)] text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
              <th className="px-4 py-3">Fecha transaccion</th>
              <th className="px-4 py-3">Contraparte / Detalle</th>
              <th className="px-4 py-3">Banco</th>
              <th className="px-4 py-3">Tipo</th>
              <th className="px-4 py-3 text-right">Monto</th>
              <th className="px-4 py-3 text-right">Accion</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border)]">
            {items.map((item) => {
              const typeLabel = getTransactionTypeLabel(item.transaction_type)
              const typeTone = getTransactionTypeTone(item.transaction_type)
              const counterparty = getTransactionCounterpartyLabel(item)
              return (
                <tr
                  key={item.id}
                  className="transition-colors hover:bg-[var(--color-surface-muted)]/60"
                >
                  <td className="whitespace-nowrap px-4 py-3.5 text-xs tabular-nums text-[var(--color-text)]">
                    <div>{formatTransactionDate(item.transaction_date, item.transaction_time)}</div>
                    {item.reference ? (
                      <div className="mt-0.5 text-[11px] text-[var(--color-text-muted)]">
                        Ref: {item.reference}
                      </div>
                    ) : null}
                  </td>
                  <td className="max-w-xs px-4 py-3.5">
                    <div className="truncate font-medium text-[var(--color-text)]">
                      {counterparty}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-[var(--color-text-muted)]">
                      {item.source_account_masked
                        ? `Origen: ${item.source_account_masked}`
                        : item.card_number_masked
                          ? `Tarjeta: ${item.card_number_masked}`
                          : item.bank_name}
                      {item.destination_account_masked
                        ? ` → Destino: ${item.destination_account_masked}`
                        : ''}
                    </div>
                  </td>
                  <td className="px-4 py-3.5 text-xs font-medium text-[var(--color-text)]">
                    {item.bank_name}
                  </td>
                  <td className="px-4 py-3.5">
                    <Badge tone={typeTone}>{typeLabel}</Badge>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3.5 text-right font-semibold">
                    <MoneyText
                      amount={item.amount}
                      currency={item.currency}
                      direction={item.direction}
                    />
                  </td>
                  <td className="whitespace-nowrap px-4 py-3.5 text-right">
                    <Link
                      to={`/movements/${item.id}`}
                      state={{ transactionIds: navIds }}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-md)] border border-[var(--color-border)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-muted)]"
                    >
                      <Eye size={14} aria-hidden="true" />
                      Detalle
                    </Link>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Vista de tarjetas en movil */}
      <div className="divide-y divide-[var(--color-border)] md:hidden">
        {items.map((item) => {
          const typeLabel = getTransactionTypeLabel(item.transaction_type)
          const typeTone = getTransactionTypeTone(item.transaction_type)
          const counterparty = getTransactionCounterpartyLabel(item)
          return (
            <div key={item.id} className="space-y-2 p-4">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate font-medium text-[var(--color-text)]">{counterparty}</p>
                  <p className="text-xs text-[var(--color-text-muted)]">
                    {formatTransactionDate(item.transaction_date, item.transaction_time)} ·{' '}
                    {item.bank_name}
                  </p>
                </div>
                <div className="shrink-0 text-right font-semibold">
                  <MoneyText
                    amount={item.amount}
                    currency={item.currency}
                    direction={item.direction}
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={typeTone}>{typeLabel}</Badge>
                </div>
                <Link
                  to={`/movements/${item.id}`}
                  state={{ transactionIds: navIds }}
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent)]"
                >
                  Ver detalle →
                </Link>
              </div>
            </div>
          )
        })}
      </div>

      {/* Paginacion SQL limit/offset */}
      <div className="flex flex-col items-center justify-between gap-3 border-t border-[var(--color-border)] bg-[var(--color-surface-muted)]/50 px-4 py-3 sm:flex-row">
        <p className="text-xs text-[var(--color-text-muted)] tabular-nums">
          Mostrando {startIndex}–{endIndex} de {total} movimientos
        </p>
        <div className="flex flex-wrap items-center gap-3">
          {onLimitChange ? (
            <div className="flex items-center gap-1.5">
              <label
                htmlFor="tx-page-size"
                className="text-xs font-medium text-[var(--color-text-muted)]"
              >
                Por pagina
              </label>
              <select
                id="tx-page-size"
                value={limit}
                onChange={(e) => onLimitChange(Number(e.target.value))}
                className="rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1.5 text-xs font-medium text-[var(--color-text)]"
              >
                {PAGE_SIZE_OPTIONS.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>
          ) : null}

          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              disabled={offset <= 0}
              onClick={() => onPageChange(Math.max(0, offset - limit))}
            >
              <ChevronLeft size={15} aria-hidden="true" />
              Anterior
            </Button>
            <Button
              variant="secondary"
              disabled={!data?.has_more}
              onClick={() => onPageChange(offset + limit)}
            >
              Siguiente
              <ChevronRight size={15} aria-hidden="true" />
            </Button>
          </div>
        </div>
      </div>
    </Card>
  )
}
