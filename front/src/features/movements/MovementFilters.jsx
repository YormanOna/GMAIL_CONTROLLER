import { RotateCcw, Search } from 'lucide-react'
import { Button, Card } from '../../components'
import { RELATIONSHIP_META, TRANSACTION_TYPE_LABELS } from '../../lib/transactions'

export function MovementFilters({
  filters,
  banks = [],
  mappings = [],
  onChangeFilter,
  onResetFilters,
}) {
  const hasAnyFilter = Boolean(
    filters.search ||
      filters.bank_code ||
      filters.label_id ||
      filters.transaction_type ||
      filters.account_relationship ||
      filters.date_from ||
      filters.date_to,
  )

  return (
    <Card className="p-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="sm:col-span-2">
          <label
            htmlFor="tx-search"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Buscar por comercio, beneficiario, referencia o cuenta
          </label>
          <div className="relative">
            <Search
              size={15}
              aria-hidden="true"
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-text-muted)]"
            />
            <input
              id="tx-search"
              type="search"
              value={filters.search}
              onChange={(e) => onChangeFilter('search', e.target.value)}
              placeholder="Ej. Supermaxi, referencia, ****5241..."
              className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] py-2 pl-9 pr-3 text-sm text-[var(--color-text)]"
            />
          </div>
        </div>

        <div>
          <label
            htmlFor="tx-bank"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Banco
          </label>
          <select
            id="tx-bank"
            value={filters.bank_code}
            onChange={(e) => onChangeFilter('bank_code', e.target.value)}
            className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
          >
            <option value="">Todos los bancos</option>
            {banks.map((b) => (
              <option key={b.code} value={b.code}>
                {b.name}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="tx-label"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Etiqueta Gmail
          </label>
          <select
            id="tx-label"
            value={filters.label_id}
            onChange={(e) => onChangeFilter('label_id', e.target.value)}
            className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
          >
            <option value="">Todas las etiquetas</option>
            {mappings.map((m) => (
              <option key={m.label_id} value={m.label_id}>
                {m.label_name}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="tx-type"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Tipo de movimiento
          </label>
          <select
            id="tx-type"
            value={filters.transaction_type}
            onChange={(e) => onChangeFilter('transaction_type', e.target.value)}
            className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
          >
            <option value="">Todos los tipos</option>
            {Object.entries(TRANSACTION_TYPE_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="tx-relationship"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Relacion de cuenta
          </label>
          <select
            id="tx-relationship"
            value={filters.account_relationship}
            onChange={(e) => onChangeFilter('account_relationship', e.target.value)}
            className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
          >
            <option value="">Todas las relaciones</option>
            {Object.entries(RELATIONSHIP_META).map(([key, meta]) => (
              <option key={key} value={key}>
                {meta.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="tx-date-from"
            className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
          >
            Desde (fecha tx)
          </label>
          <input
            id="tx-date-from"
            type="date"
            value={filters.date_from}
            onChange={(e) => onChangeFilter('date_from', e.target.value)}
            className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
          />
        </div>

        <div className="flex items-end gap-2">
          <div className="flex-1">
            <label
              htmlFor="tx-date-to"
              className="mb-1 block text-xs font-medium text-[var(--color-text-muted)]"
            >
              Hasta (fecha tx)
            </label>
            <input
              id="tx-date-to"
              type="date"
              value={filters.date_to}
              onChange={(e) => onChangeFilter('date_to', e.target.value)}
              className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-text)]"
            />
          </div>
          {hasAnyFilter ? (
            <Button
              variant="secondary"
              onClick={onResetFilters}
              title="Limpiar filtros"
              aria-label="Limpiar filtros"
            >
              <RotateCcw size={15} aria-hidden="true" />
            </Button>
          ) : null}
        </div>
      </div>
    </Card>
  )
}
