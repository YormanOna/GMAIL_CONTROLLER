import { CheckCircle2, Clock, RefreshCw, Tag } from 'lucide-react'
import { Badge, Button, Card, EmptyState, ErrorState, Skeleton } from '../../components'

function formatTimestamp(isoStr) {
  if (!isoStr) return 'Sin sincronizar'
  try {
    return new Intl.DateTimeFormat('es-EC', {
      dateStyle: 'short',
      timeStyle: 'short',
    }).format(new Date(isoStr))
  } catch {
    return isoStr
  }
}

export function LabelListPanel({
  labels,
  isLoading,
  error,
  selectedLabelId,
  onSelectLabel,
  onRefresh,
  isRefreshing = false,
}) {
  if (isLoading) {
    return (
      <Card>
        <div className="space-y-3" aria-label="Cargando etiquetas de Gmail">
          <Skeleton className="h-5 w-40" />
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      </Card>
    )
  }

  if (error) {
    return (
      <ErrorState
        title="Error al consultar etiquetas de Gmail"
        message={error.message}
        onRetry={onRefresh}
      />
    )
  }

  if (!labels || labels.length === 0) {
    return (
      <EmptyState
        icon={Tag}
        title="No hay etiquetas personalizadas en Gmail"
        description="Crea al menos una etiqueta para tus correos bancarios en Gmail y vuelve a actualizar."
        action={
          <Button variant="secondary" onClick={onRefresh} loading={isRefreshing}>
            <RefreshCw size={16} aria-hidden="true" />
            Actualizar etiquetas
          </Button>
        }
      />
    )
  }

  return (
    <Card>
      <div className="mb-4 flex items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-[var(--color-text)]">
            1. Selecciona una etiqueta de Gmail
          </h2>
          <p className="text-xs text-[var(--color-text-muted)]">
            Identificada por ID unico de Gmail, con su estado local en SQLite.
          </p>
        </div>
        <Button variant="secondary" onClick={onRefresh} loading={isRefreshing}>
          <RefreshCw size={16} aria-hidden="true" />
          Actualizar
        </Button>
      </div>

      <div role="radiogroup" aria-label="Etiquetas personalizadas de Gmail" className="space-y-2.5">
        {labels.map((label) => {
          const selected = selectedLabelId === label.id
          return (
            <button
              key={label.id}
              type="button"
              role="radio"
              aria-checked={selected}
              onClick={() => onSelectLabel(label)}
              className={`w-full rounded-[var(--radius-md)] border p-3.5 text-left transition-colors ${
                selected
                  ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)]'
                  : 'border-[var(--color-border)] bg-[var(--color-surface)] hover:bg-[var(--color-surface-muted)]'
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Tag size={16} className="shrink-0 text-[var(--color-accent)]" aria-hidden="true" />
                  <span className="font-medium text-[var(--color-text)]">{label.name}</span>
                </div>
                <span className="text-xs font-medium tabular-nums text-[var(--color-text-muted)]">
                  {label.messages_total} msgs
                </span>
              </div>

              <div className="mt-2 flex flex-wrap items-center gap-2">
                {label.mapped_bank_code ? (
                  <Badge tone="accent">Banco: {label.mapped_bank_code}</Badge>
                ) : (
                  <Badge tone="neutral">Sin banco asociado</Badge>
                )}

                {label.backfill_completed === true ? (
                  <Badge tone="success">
                    <CheckCircle2 size={14} aria-hidden="true" />
                    Historial completo
                  </Badge>
                ) : label.mapped_bank_code ? (
                  <Badge tone="warning">
                    <Clock size={14} aria-hidden="true" />
                    Historial pendiente
                  </Badge>
                ) : null}

                <span className="text-xs text-[var(--color-text-muted)]">
                  Ultima sync: {formatTimestamp(label.last_synced_at_utc)}
                </span>
              </div>
            </button>
          )
        })}
      </div>
    </Card>
  )
}
