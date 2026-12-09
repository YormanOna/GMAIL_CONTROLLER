import { useEffect, useState } from 'react'
import { Ban, CheckCircle2, Download, X } from 'lucide-react'
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  ProgressBar,
  Skeleton,
} from '../../components'
import { useCancelSyncJob, useSyncJob } from '../../hooks/useSyncJob'
import { notifyAuthExpired } from '../../lib/errors'

const STAGE_TEXT = {
  QUEUED: 'En cola para iniciar...',
  CONNECTING: 'Conectando con Gmail...',
  DISCOVERING: 'Buscando bloque de 50 correos...',
  FETCHING_RAW: 'Descargando correos del lote...',
  CLEANING_PARSING: 'Limpiando y extrayendo movimientos...',
  SAVING: 'Guardando movimientos en SQLite...',
  COMPLETED: 'Lote completado',
  CANCELLED: 'Procesamiento cancelado',
  FAILED: 'Error en el procesamiento',
}

export function LiveSyncBar({
  hasActiveJob,
  targetMapping = null,
  onLoadOlderBatch = null,
  isStartingBackfill = false,
  backfillError = null,
  backfillCooldownSeconds = 0,
  activeJobId = '',
  onDismissJob = null,
}) {
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false)
  const { data: job, isLoading: jobLoading } = useSyncJob(activeJobId)
  const cancelMutation = useCancelSyncJob()

  useEffect(() => {
    if (job?.status === 'FAILED' && job?.error_code === 'TOKEN_EXPIRED') {
      notifyAuthExpired(new Error(job.error_message || 'Sesion Gmail expirada.'))
    }
  }, [job?.status, job?.error_code, job?.error_message])

  const backfillCompleted = Boolean(targetMapping?.checkpoint?.backfill_completed)
  const isJobRunning = Boolean(job && (job.status === 'QUEUED' || job.status === 'RUNNING'))
  const isJobTerminal = Boolean(job && !isJobRunning)

  const expectedBatchTarget = job
    ? Math.max(
        job.fetched_and_processed,
        job.discovered_ids - job.skipped_already_processed - job.skipped_conflicts,
      )
    : 0
  const isIndeterminate =
    Boolean(isJobRunning) &&
    Boolean(
      job.discovered_ids <= 0 ||
        job.stage === 'QUEUED' ||
        job.stage === 'CONNECTING' ||
        job.stage === 'DISCOVERING',
    )

  const busy = hasActiveJob || isJobRunning || isStartingBackfill

  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-[var(--color-text)]">
              {targetMapping ? `Etiqueta: ${targetMapping.label_name}` : 'Sincronizacion Gmail'}
            </span>
            {backfillCompleted ? (
              <Badge tone="success">Historial completo</Badge>
            ) : (
              <Badge tone="neutral">Actualizacion silenciosa activa</Badge>
            )}
          </div>
          <p className="text-xs text-[var(--color-text-muted)]">
            Los correos nuevos se detectan automaticamente en segundo plano sin interrumpir tu lectura.
          </p>
          {backfillError && backfillCooldownSeconds === 0 ? (
            <p role="alert" className="text-xs text-[var(--color-outflow)]">
              {backfillError}
            </p>
          ) : null}
          {backfillCooldownSeconds > 0 ? (
            <p className="text-xs text-[var(--color-warning)]">
              Limite temporal de Gmail activo. Reintenta en {backfillCooldownSeconds}s.
            </p>
          ) : null}
        </div>

        {onLoadOlderBatch ? (
          <Button
            variant="primary"
            disabled={
              !targetMapping || busy || backfillCompleted || backfillCooldownSeconds > 0
            }
            loading={isStartingBackfill}
            onClick={onLoadOlderBatch}
          >
            <Download size={15} aria-hidden="true" />
            {backfillCompleted
              ? 'Historial completo'
              : busy
                ? 'Procesando 50 mensajes...'
                : 'Procesar 50 mensajes mas'}
          </Button>
        ) : null}
      </div>

      {activeJobId && jobLoading && !job ? (
        <div className="border-t border-[var(--color-border)] pt-3">
          <Skeleton className="h-6 w-full" />
        </div>
      ) : null}

      {job ? (
        <div className="space-y-2 border-t border-[var(--color-border)] pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--color-text)]">
              {job.status === 'COMPLETED' ? (
                <CheckCircle2
                  size={15}
                  className="text-[var(--color-inflow)]"
                  aria-hidden="true"
                />
              ) : null}
              {STAGE_TEXT[job.stage] || STAGE_TEXT[job.status] || job.stage}
            </span>

            <div className="flex items-center gap-3 text-[var(--color-text-muted)] tabular-nums">
              <span>
                Procesados: <strong className="text-[var(--color-text)]">{job.fetched_and_processed}</strong>
              </span>
              <span>
                Nuevos: <strong className="text-[var(--color-inflow)]">+{job.new_transactions}</strong>
              </span>
              {job.non_transactional > 0 ? (
                <span>Omitidos: {job.non_transactional}</span>
              ) : null}
              {isJobRunning ? (
                <button
                  type="button"
                  disabled={job.cancel_requested || cancelMutation.isPending}
                  onClick={() => setConfirmCancelOpen(true)}
                  className="inline-flex items-center gap-1 font-medium text-[var(--color-outflow)] hover:underline disabled:opacity-50"
                >
                  <Ban size={13} aria-hidden="true" />
                  {job.cancel_requested ? 'Cancelando...' : 'Cancelar'}
                </button>
              ) : null}
              {isJobTerminal && onDismissJob ? (
                <button
                  type="button"
                  onClick={onDismissJob}
                  aria-label="Cerrar progreso"
                  className="inline-flex items-center rounded p-0.5 text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)] hover:text-[var(--color-text)]"
                >
                  <X size={14} aria-hidden="true" />
                </button>
              ) : null}
            </div>
          </div>

          <ProgressBar
            label={
              isIndeterminate
                ? 'Preparando bloque de 50 mensajes en Gmail...'
                : `${job.fetched_and_processed} de ${Math.max(1, expectedBatchTarget)} mensajes del bloque`
            }
            indeterminate={isIndeterminate}
            value={job.fetched_and_processed}
            max={Math.max(1, expectedBatchTarget)}
          />

          {job.status === 'FAILED' && job.error_message ? (
            <p role="alert" className="text-xs text-[var(--color-outflow)]">
              {job.error_code ? `[${job.error_code}] ` : ''}
              {job.error_message}
            </p>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmCancelOpen}
        title="Cancelar procesamiento de 50 mensajes"
        description="El bloque en curso se detendra al finalizar la etapa segura actual para conservar el checkpoint."
        confirmLabel="Si, cancelar"
        cancelLabel="Seguir procesando"
        confirmVariant="danger"
        loading={cancelMutation.isPending}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={() => {
          if (!job) return
          cancelMutation.mutate(job.job_id, {
            onSettled: () => setConfirmCancelOpen(false),
          })
        }}
      />
    </Card>
  )
}
