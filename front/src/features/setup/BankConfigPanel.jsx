import { Landmark, Play } from 'lucide-react'
import { Badge, Button, Card, ErrorState, Skeleton } from '../../components'

export function BankConfigPanel({
  selectedLabel,
  banks,
  banksLoading,
  banksError,
  onRetryBanks,
  selectedBankCode,
  onChangeBankCode,
  onStartProcessing,
  isSubmitting = false,
  hasActiveJob = false,
  cooldownSeconds = 0,
  actionError = null,
}) {
  const activeBank = banks?.find((b) => b.code === selectedBankCode) || null
  const isReassignment =
    Boolean(selectedLabel?.mapped_bank_code) &&
    Boolean(selectedBankCode) &&
    selectedLabel.mapped_bank_code !== selectedBankCode

  return (
    <Card>
      <h2 className="text-base font-semibold text-[var(--color-text)]">
        2. Banco y procesamiento
      </h2>
      <p className="mt-1 text-xs text-[var(--color-text-muted)]">
        Los bancos disponibles se cargan dinamicamente desde BankRegistry.
      </p>

      <div className="mt-4 space-y-4">
        {banksLoading ? (
          <div className="space-y-2">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : banksError ? (
          <ErrorState
            title="Error cargando bancos registrados"
            message={banksError.message}
            onRetry={onRetryBanks}
          />
        ) : (
          <div>
            <label
              htmlFor="bank-select"
              className="mb-1.5 block text-sm font-medium text-[var(--color-text)]"
            >
              Banco asociado a la etiqueta
            </label>
            <div className="relative">
              <select
                id="bank-select"
                value={selectedBankCode}
                onChange={(e) => onChangeBankCode(e.target.value)}
                disabled={!selectedLabel}
                className="w-full rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2.5 text-sm text-[var(--color-text)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <option value="">Selecciona un banco...</option>
                {(banks || []).map((bank) => (
                  <option key={bank.code} value={bank.code}>
                    {bank.name} ({bank.country} · {bank.default_currency})
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}

        {selectedLabel ? (
          <div className="space-y-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3.5 text-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[var(--color-text-muted)]">Etiqueta:</span>
              <span className="font-medium text-[var(--color-text)]">{selectedLabel.name}</span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-[var(--color-text-muted)]">Mensajes en Gmail:</span>
              <span className="font-medium tabular-nums text-[var(--color-text)]">
                {selectedLabel.messages_total}
              </span>
            </div>
            {activeBank ? (
              <div className="flex items-center justify-between gap-2">
                <span className="text-[var(--color-text-muted)]">Banco seleccionado:</span>
                <span className="inline-flex items-center gap-1 font-medium text-[var(--color-text)]">
                  <Landmark size={16} aria-hidden="true" />
                  {activeBank.name}
                </span>
              </div>
            ) : null}
            {isReassignment ? (
              <div className="pt-1">
                <Badge tone="warning">
                  Reasignacion: antes asociada a {selectedLabel.mapped_bank_code}
                </Badge>
              </div>
            ) : null}
          </div>
        ) : (
          <p className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border)] p-3.5 text-sm text-[var(--color-text-muted)]">
            Elige una etiqueta de la lista izquierda para configurar y procesar un bloque de 50 mensajes.
          </p>
        )}

        {cooldownSeconds > 0 ? (
          <div
            role="status"
            aria-live="polite"
            className="rounded-[var(--radius-md)] border border-[var(--color-warning)]/40 bg-[var(--color-warning-soft)] p-3 text-sm text-[var(--color-text)]"
          >
            Limite temporal de Gmail activo. Podras reintentar en{' '}
            <span className="font-semibold tabular-nums">{cooldownSeconds}s</span>.
          </div>
        ) : null}

        {actionError && cooldownSeconds === 0 ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--color-outflow)]/30 bg-[var(--color-outflow-soft)] p-3 text-sm text-[var(--color-outflow)]"
          >
            {actionError}
          </div>
        ) : null}

        <Button
          className="w-full"
          disabled={!selectedLabel || !selectedBankCode || hasActiveJob || cooldownSeconds > 0}
          loading={isSubmitting}
          onClick={onStartProcessing}
        >
          <Play size={16} aria-hidden="true" />
          {hasActiveJob
            ? 'Sincronizacion en curso...'
            : cooldownSeconds > 0
              ? `Espera ${cooldownSeconds}s`
              : 'Procesar bloque de 50 mensajes'}
        </Button>

        <p className="text-xs text-[var(--color-text-muted)]">
          Gmail limita descargas masivas simultaneas; por eso cada ejecucion procesa hasta 50
          mensajes y guarda el progreso en SQLite para continuar cuando lo necesites.
        </p>
      </div>
    </Card>
  )
}
