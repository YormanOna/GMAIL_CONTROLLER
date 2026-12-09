import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { fetchLabels, fetchSyncJobs } from '../api/endpoints'
import { ConfirmDialog, PageHeader, Toast } from '../components'
import { BankConfigPanel } from '../features/setup/BankConfigPanel'
import { LabelListPanel } from '../features/setup/LabelListPanel'
import { SyncProgressPanel } from '../features/sync/SyncProgressPanel'
import { useBanks } from '../hooks/useBanks'
import { LABELS_QUERY_KEY, useLabels } from '../hooks/useLabels'
import { useActiveSyncJobs, useStartSyncJob, useSyncJob } from '../hooks/useSyncJob'

export function WorkspaceSetupPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const queryClient = useQueryClient()

  const urlJobId = searchParams.get('job') || ''

  const {
    data: labelsData,
    isLoading: labelsLoading,
    isFetching: labelsRefreshing,
    error: labelsError,
    refetch: refetchLabels,
  } = useLabels()
  const {
    data: banksData,
    isLoading: banksLoading,
    error: banksError,
    refetch: refetchBanks,
  } = useBanks()
  const { data: jobsData } = useActiveSyncJobs()
  const { data: currentJobData } = useSyncJob(urlJobId)
  const startJobMutation = useStartSyncJob()

  const [manualLabelId, setManualLabelId] = useState('')
  const [manualBankCode, setManualBankCode] = useState('')
  const [actionError, setActionError] = useState(null)
  const [toastMsg, setToastMsg] = useState('')
  const [cooldownSeconds, setCooldownSeconds] = useState(0)
  const [reassignPayload, setReassignPayload] = useState(null)

  const labels = useMemo(() => labelsData?.labels || [], [labelsData])
  const banks = useMemo(() => banksData?.banks || [], [banksData])

  // Reenganchar automaticamente un job activo tras recargar si la URL no tiene ?job=
  useEffect(() => {
    if (urlJobId || !jobsData?.items?.length) return
    const active = jobsData.items.find(
      (j) => j.status === 'QUEUED' || j.status === 'RUNNING',
    )
    if (active) {
      setSearchParams({ job: active.job_id }, { replace: true })
    }
  }, [urlJobId, jobsData, setSearchParams])

  // Cuenta atras para cooldown (GMAIL_RATE_LIMITED / GMAIL_UNAVAILABLE)
  useEffect(() => {
    if (cooldownSeconds <= 0) return undefined
    const timer = window.setInterval(() => {
      setCooldownSeconds((prev) => (prev > 1 ? prev - 1 : 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [cooldownSeconds])

  const selectedLabelId = useMemo(() => {
    if (manualLabelId && labels.some((l) => l.id === manualLabelId)) {
      return manualLabelId
    }
    const preMapped = labels.find((l) => Boolean(l.mapped_bank_code)) || labels[0]
    return preMapped?.id || ''
  }, [manualLabelId, labels])

  const selectedLabel = useMemo(
    () => labels.find((l) => l.id === selectedLabelId) || null,
    [labels, selectedLabelId],
  )

  const selectedBankCode = manualBankCode || selectedLabel?.mapped_bank_code || banks[0]?.code || ''

  const activeJobForSelectedLabel = useMemo(() => {
    if (!selectedLabel) return null
    if (
      currentJobData &&
      currentJobData.label_id === selectedLabel.id &&
      (currentJobData.status === 'QUEUED' || currentJobData.status === 'RUNNING')
    ) {
      return currentJobData
    }
    return (
      (jobsData?.items || []).find(
        (j) =>
          j.label_id === selectedLabel.id &&
          (j.status === 'QUEUED' || j.status === 'RUNNING'),
      ) || null
    )
  }, [selectedLabel, currentJobData, jobsData])

  const handleSelectLabel = (label) => {
    setManualLabelId(label.id)
    setActionError(null)
    if (label.mapped_bank_code) {
      setManualBankCode(label.mapped_bank_code)
    } else if (!manualBankCode && banks.length > 0) {
      setManualBankCode(banks[0].code)
    } else {
      setManualBankCode('')
    }
  }

  const handleRefreshLabels = async () => {
    await queryClient.fetchQuery({
      queryKey: LABELS_QUERY_KEY,
      queryFn: ({ signal }) => fetchLabels({ refresh: true, signal }),
    })
    refetchLabels()
  }

  const submitSyncJob = async ({ allowReassignment = false, mode = 'auto' } = {}) => {
    if (!selectedLabel || !selectedBankCode) return
    setActionError(null)

    const payload = {
      label_id: selectedLabel.id,
      label_name: selectedLabel.name,
      bank_code: selectedBankCode,
      mode,
      max_batches: 1,
      allow_bank_reassignment: allowReassignment,
    }

    try {
      const created = await startJobMutation.mutateAsync(payload)
      setReassignPayload(null)
      setSearchParams({ job: created.job_id }, { replace: true })
    } catch (err) {
      if (err?.code === 'BANK_REASSIGNMENT_BLOCKED') {
        setReassignPayload(payload)
        return
      }
      if (err?.code === 'JOB_ALREADY_RUNNING') {
        try {
          const listRes = await fetchSyncJobs({ limit: 15, offset: 0 })
          const existing = (listRes?.items || []).find(
            (j) =>
              j.label_id === selectedLabel.id &&
              (j.status === 'QUEUED' || j.status === 'RUNNING'),
          )
          if (existing) {
            setSearchParams({ job: existing.job_id }, { replace: true })
            setToastMsg('Se reengancho el procesamiento activo de esta etiqueta.')
            return
          }
        } catch {
          // Si falla la consulta auxiliar, mostrar mensaje normal abajo
        }
      }
      if (err?.code === 'GMAIL_RATE_LIMITED' || err?.code === 'GMAIL_UNAVAILABLE') {
        setCooldownSeconds(err.retryAfter || 30)
      }
      setActionError(err?.message || 'No se pudo iniciar la sincronizacion.')
    }
  }

  const handleConfirmReassign = () => {
    setReassignPayload(null)
    submitSyncJob({ allowReassignment: true })
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Etiquetas y procesamiento de lotes"
        subtitle="Selecciona la etiqueta Gmail y el banco asociado para procesar mensajes en bloques de 50."
      />

      {toastMsg ? (
        <Toast message={toastMsg} tone="info" onDismiss={() => setToastMsg('')} />
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <LabelListPanel
            labels={labels}
            isLoading={labelsLoading}
            error={labelsError}
            selectedLabelId={selectedLabelId}
            onSelectLabel={handleSelectLabel}
            onRefresh={handleRefreshLabels}
            isRefreshing={labelsRefreshing}
          />
        </div>

        <div className="lg:col-span-5">
          <BankConfigPanel
            selectedLabel={selectedLabel}
            banks={banks}
            banksLoading={banksLoading}
            banksError={banksError}
            onRetryBanks={() => refetchBanks()}
            selectedBankCode={selectedBankCode}
            onChangeBankCode={(code) => {
              setManualBankCode(code)
              setActionError(null)
            }}
            onStartProcessing={() => submitSyncJob({ allowReassignment: false })}
            isSubmitting={startJobMutation.isPending}
            hasActiveJob={Boolean(activeJobForSelectedLabel)}
            cooldownSeconds={cooldownSeconds}
            actionError={actionError}
          />
        </div>
      </div>

      {urlJobId ? (
        <SyncProgressPanel
          jobId={urlJobId}
          onLoadNextBatch={() => submitSyncJob({ allowReassignment: false, mode: 'backfill' })}
          isStartingNextBatch={startJobMutation.isPending}
          onDismiss={() => {
            const next = new URLSearchParams(searchParams)
            next.delete('job')
            setSearchParams(next, { replace: true })
          }}
        />
      ) : null}

      <ConfirmDialog
        open={Boolean(reassignPayload)}
        title="Reasignar banco de etiqueta"
        description={`La etiqueta "${selectedLabel?.name || ''}" ya esta asociada a "${selectedLabel?.mapped_bank_code || ''}". Confirmas cambiar su banco a "${selectedBankCode}"?`}
        confirmLabel="Confirmar reasignacion"
        cancelLabel="Cancelar"
        confirmVariant="primary"
        loading={startJobMutation.isPending}
        onCancel={() => setReassignPayload(null)}
        onConfirm={handleConfirmReassign}
      />
    </div>
  )
}
