import { ArrowLeft, ChevronLeft, ChevronRight, ShieldAlert } from 'lucide-react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  Badge,
  Button,
  Card,
  ErrorState,
  MoneyText,
  PageHeader,
  Skeleton,
} from '../components'
import { useTransactionDetail } from '../hooks/useTransactions'
import {
  formatIsoDateTime,
  formatTransactionDate,
  getDirectionMeta,
  getRelationshipMeta,
  getTransactionCounterpartyLabel,
  getTransactionTypeLabel,
} from '../lib/transactions'

function DetailRow({ label, value, mono = false }) {
  if (value === null || value === undefined || value === '') return null
  return (
    <div className="flex flex-col gap-0.5 border-b border-[var(--color-border)]/70 py-2.5 last:border-b-0 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
      <dt className="text-xs font-medium text-[var(--color-text-muted)]">{label}</dt>
      <dd className={`text-sm text-[var(--color-text)] ${mono ? 'font-mono text-xs' : ''}`}>
        {value}
      </dd>
    </div>
  )
}

export function MovementDetailPage() {
  const { id } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { data: detail, isLoading, error, refetch } = useTransactionDetail(id)

  const navIds = Array.isArray(location.state?.transactionIds)
    ? location.state.transactionIds
    : []
  const numericId = Number(id)
  const currentIdx = navIds.indexOf(numericId)
  const prevId = currentIdx > 0 ? navIds[currentIdx - 1] : null
  const nextId = currentIdx >= 0 && currentIdx < navIds.length - 1 ? navIds[currentIdx + 1] : null

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Detalle de movimiento #${id}`}
        subtitle="Informacion financiera normalizada separada de los metadatos del correo."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {prevId ? (
              <Button
                variant="secondary"
                onClick={() =>
                  navigate(`/movements/${prevId}`, { state: { transactionIds: navIds } })
                }
              >
                <ChevronLeft size={15} aria-hidden="true" />
                Anterior
              </Button>
            ) : null}
            {nextId ? (
              <Button
                variant="secondary"
                onClick={() =>
                  navigate(`/movements/${nextId}`, { state: { transactionIds: navIds } })
                }
              >
                Siguiente
                <ChevronRight size={15} aria-hidden="true" />
              </Button>
            ) : null}
            <Link
              to="/movements"
              className="inline-flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2.5 text-sm font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-muted)]"
            >
              <ArrowLeft size={15} aria-hidden="true" />
              Volver a movimientos
            </Link>
          </div>
        }
      />

      {isLoading ? (
        <Card className="space-y-4 p-5">
          <Skeleton className="h-8 w-64" />
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-32 w-full" />
        </Card>
      ) : error ? (
        <ErrorState
          title="No se pudo cargar el detalle del movimiento"
          message={error.message}
          onRetry={() => refetch()}
        />
      ) : detail ? (
        <div className="space-y-6">
          <Card className="p-5">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={getDirectionMeta(detail.direction).tone}>
                    {getDirectionMeta(detail.direction).label}
                  </Badge>
                  <Badge tone="neutral">{getTransactionTypeLabel(detail.transaction_type)}</Badge>
                  <Badge tone={getRelationshipMeta(detail.account_relationship).tone}>
                    {getRelationshipMeta(detail.account_relationship).label}
                  </Badge>
                </div>
                <h2 className="text-xl font-semibold text-[var(--color-text)]">
                  {getTransactionCounterpartyLabel(detail)}
                </h2>
                <p className="text-xs text-[var(--color-text-muted)]">
                  {detail.bank_name} ({detail.bank_code}) · Notificacion:{' '}
                  {detail.notification_type}
                </p>
              </div>

              <div className="text-left sm:text-right">
                <p className="text-xs font-medium text-[var(--color-text-muted)]">
                  Monto de transaccion
                </p>
                <p className="mt-1 text-3xl font-bold">
                  <MoneyText
                    amount={detail.amount}
                    currency={detail.currency}
                    direction={detail.direction}
                  />
                </p>
                <p className="mt-1 text-xs text-[var(--color-text-muted)]">
                  Moneda: {detail.currency} ({detail.currency_source})
                </p>
              </div>
            </div>

            {detail.account_relationship === 'UNKNOWN' ? (
              <div className="mt-4 flex flex-col gap-2 rounded-[var(--radius-md)] border border-[var(--color-warning)]/30 bg-[var(--color-warning-soft)] p-3 text-xs text-[var(--color-warning)] sm:flex-row sm:items-center sm:justify-between">
                <span className="inline-flex items-center gap-2">
                  <ShieldAlert size={15} aria-hidden="true" />
                  Relacion de cuenta sin confirmar. Registra tus cuentas o tarjetas para clasificar movimientos internos y externos.
                </span>
                <Link to="/accounts" className="font-semibold underline">
                  Ir a Cuentas propias
                </Link>
              </div>
            ) : null}
          </Card>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card>
              <h3 className="mb-3 text-base font-semibold text-[var(--color-text)]">
                Datos financieros extraidos
              </h3>
              <dl>
                <DetailRow
                  label="Fecha y hora de transaccion"
                  value={formatTransactionDate(detail.transaction_date, detail.transaction_time)}
                />
                <DetailRow label="Referencia bancaria" value={detail.reference} mono />
                <DetailRow label="Cuenta origen" value={detail.source_account_masked} mono />
                <DetailRow label="Cuenta destino" value={detail.destination_account_masked} mono />
                <DetailRow label="Banco destino" value={detail.destination_bank} />
                <DetailRow label="Tarjeta enmascarada" value={detail.card_number_masked} mono />
                <DetailRow label="Comercio" value={detail.merchant} />
                <DetailRow label="Cajero automatico" value={detail.atm_location} />
                <DetailRow label="Empresa de servicio" value={detail.service_provider} />
                <DetailRow label="Contrapartida / Suministro" value={detail.service_reference} mono />
                {detail.base_amount ? (
                  <DetailRow
                    label="Valor base"
                    value={
                      <MoneyText amount={detail.base_amount} currency={detail.currency} />
                    }
                  />
                ) : null}
                {detail.fee_amount ? (
                  <DetailRow
                    label="Comision"
                    value={
                      <MoneyText amount={detail.fee_amount} currency={detail.currency} />
                    }
                  />
                ) : null}
                <DetailRow label="Beneficiario" value={detail.beneficiary} />
                <DetailRow label="Concepto / Descripcion" value={detail.description} />
              </dl>
            </Card>

            <Card>
              <h3 className="mb-3 text-base font-semibold text-[var(--color-text)]">
                Metadatos del correo (referencia Gmail)
              </h3>
              <dl>
                <DetailRow label="Asunto" value={detail.email_subject} />
                <DetailRow label="Remitente" value={detail.email_sender} />
                <DetailRow
                  label="Etiqueta origen"
                  value={detail.mapping_label_name || detail.mapping_label_id}
                />
                <DetailRow
                  label="Fecha del correo (distinta de fecha real)"
                  value={formatIsoDateTime(detail.email_date_iso)}
                />
                <DetailRow label="ID unico Gmail (email_id)" value={detail.email_id} mono />
                <DetailRow label="Estado de parseo" value={detail.email_parse_status} />
                <DetailRow label="Version parser" value={detail.parser_version} mono />
              </dl>
            </Card>
          </div>

          <Card>
            <h3 className="mb-2 text-base font-semibold text-[var(--color-text)]">
              Contenido limpio sanitizado (solo texto)
            </h3>
            <p className="mb-3 text-xs text-[var(--color-text-muted)]">
              Generado por la limpieza especifica del banco y protegido contra exposicion de codigos sensibles o HTML ejecutable.
            </p>
            <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-4 font-mono text-xs text-[var(--color-text)]">
              {detail.sanitized_clean_content || 'Sin contenido limpio disponible.'}
            </pre>
          </Card>
        </div>
      ) : null}
    </div>
  )
}
