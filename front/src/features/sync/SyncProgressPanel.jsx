import { useEffect, useState } from 'react'
import { ArrowRight, Ban, AlertTriangle, Download } from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  ErrorState,
  ProgressBar,
  Skeleton,
  StatCard,
  Stepper,
} from '../../components'
import { useCancelSyncJob, useSyncJob } from '../../hooks/useSyncJob'
import { notifyAuthExpired } from '../../lib/errors'

const STATUS_BADGE = {
  QUEUED: { tone: 'neutral', label: 'En cola' },
  RUNNING: { tone: 'accent', label: 'Procesando' },
  COMPLETED: { tone: 'success', label: 'Completado' },
  CANCELLED: { tone: 'warning', label: 'Cancelado' },
  FAILED: { tone: 'danger', label: 'Error' },
}

export function SyncProgressPanel({
  jobId,
  onDismiss = null,
  showMovementsLink = true,
  onLoadNextBatch = null,
  isStartingNextBatch = false,
}) {
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false)
  const { data: job, isLoading, error, refetch } = useSyncJob(jobId)
  const cancelMutation = useCancelSyncJob()

  useEffect(() => {
    if (job?.status === 'FAILED' && job?.error_code === 'TOKEN_EXPIRED') {
      notifyAuthExpired(new Error(job.error_message || 'Sesion Gmail expirada.'))
    }
  }, [job?.status, job?.error_code, job?.error_message])

  if (!jobId) return null

  if (isLoading && !job) {
    return (
      <Card>
        <div className="space-y-4" aria-label="Cargando progreso del lote">
          <Skeleton className="h-6 w-56" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-3 w-full" />
        </div>
      </Card>
    )
  }

  if (error) {
    return (
      <ErrorState
        title="No se pudo consultar el estado de sincronizacion"
        message={error.message}
        onRetry={() => refetch()}
      />
    )
  }

  if (!job) return null

  const statusMeta = STATUS_BADGE[job.status] || STATUS_BADGE.QUEUED
  const isActive = job.status === 'QUEUED' || job.status === 'RUNNING'
  const isTerminal = !isActive

  const expectedBatchTarget = Math.max(
    job.fetched_and_processed,
    job.discovered_ids - job.skipped_already_processed - job.skipped_conflicts,
  )
  const isIndeterminate =
    isActive &&
    (job.discovered_ids <= 0 ||
      job.stage === 'QUEUED' ||
      job.stage === 'CONNECTING' ||
      job.stage === 'DISCOVERING')

  return (
    <Card className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-[var(--color-text)]">
              Procesamiento de lote (50 en 50)
            </h2>
            <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
            {job.batch_number > 0 ? (
              <Badge tone="neutral">Lote #{job.batch_number}</Badge>
            ) : null}
          </div>
          <p className="mt-1 text-xs text-[var(--color-text-muted)]">
            Job: <span className="font-mono">{job.job_id}</span> · Etiqueta:{' '}
            <span className="font-mono">{job.label_id}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isActive ? (
            <Button
              variant="danger"
              disabled={job.cancel_requested}
              loading={cancelMutation.isPending}
              onClick={() => setConfirmCancelOpen(true)}
            >
              <Ban size={16} aria-hidden="true" />
              {job.cancel_requested ? 'Cancelando tras lote...' : 'Cancelar'}
            </Button>
          ) : null}

          {job.status === 'COMPLETED' && !job.backfill_completed && onLoadNextBatch ? (
            <Button
              variant="primary"
              loading={isStartingNextBatch}
              onClick={() => onLoadNextBatch(job)}
            >
              <Download size={16} aria-hidden="true" />
              Cargar siguientes 50
            </Button>
          ) : null}

          {job.status === 'COMPLETED' && job.backfill_completed ? (
            <Badge tone="success">Historial completo</Badge>
          ) : null}

          {job.status === 'COMPLETED' && showMovementsLink ? (
            <Link
              to="/movements"
              className="inline-flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2.5 text-sm font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-muted)]"
            >
              Ver movimientos
              <ArrowRight size={16} aria-hidden="true" />
            </Link>
          ) : null}

          {isTerminal && onDismiss ? (
            <Button variant="secondary" onClick={onDismiss}>
              Ocultar panel
            </Button>
          ) : null}
        </div>
      </div>

      <Stepper currentStage={job.stage} status={job.status} />

      <ProgressBar
        label={
          isIndeterminate
            ? 'Explorando etiqueta en Gmail...'
            : `Mensajes procesados en lote (${job.fetched_and_processed} de ${Math.max(1, expectedBatchTarget)})`
        }
        indeterminate={isIndeterminate}
        value={job.fetched_and_processed}
        max={Math.max(1, expectedBatchTarget)}
      />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <StatCard label="Descubiertos" value={job.discovered_ids} />
        <StatCard
          label="Omitidos previos"
          value={job.skipped_already_processed + job.skipped_conflicts}
        />
        <StatCard label="Procesados" value={job.fetched_and_processed} />
        <StatCard label="Movimientos validos" value={job.new_transactions} />
        <StatCard label="No transaccionales" value={job.non_transactional} />
        <StatCard label="Errores" value={job.errors_count} />
      </div>

      {job.status === 'FAILED' && job.error_message ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--color-outflow)]/30 bg-[var(--color-outflow-soft)] p-3 text-sm text-[var(--color-outflow)]"
        >
          <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            {job.error_code ? `[${job.error_code}] ` : ''}
            {job.error_message}
          </span>
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmCancelOpen}
        title="Cancelar procesamiento en curso"
        description="El lote actual de hasta 50 mensajes terminara de guardarse de forma segura para no perder su checkpoint y se detendran los bloques siguientes."
        confirmLabel="Si, cancelar"
        cancelLabel="Seguir procesando"
        confirmVariant="danger"
        loading={cancelMutation.isPending}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={() => {
          cancelMutation.mutate(job.job_id, {
            onSettled: () => setConfirmCancelOpen(false),
          })
        }}
      />
    </Card>
  )
}
