import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowLeftRight, MailX } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { fetchSyncJobs } from '../api/endpoints'
import { PageHeader, Toast } from '../components'
import { LiveSyncBar } from '../features/movements/LiveSyncBar'
import { MovementFilters } from '../features/movements/MovementFilters'
import { MovementsTable } from '../features/movements/MovementsTable'
import { SkippedEmailsPanel } from '../features/movements/SkippedEmailsPanel'
import { SummaryStrip } from '../features/movements/SummaryStrip'
import { useBanks } from '../hooks/useBanks'
import { useCheckNew } from '../hooks/useCheckNew'
import { useMappings } from '../hooks/useMappings'
import { useActiveSyncJobs, useStartSyncJob } from '../hooks/useSyncJob'
import { useFinancialSummary, useTransactions } from '../hooks/useTransactions'

const DEFAULT_PAGE_LIMIT = 25

const INITIAL_FILTERS = {
  search: '',
  bank_code: '',
  label_id: '',
  transaction_type: '',
  account_relationship: '',
  date_from: '',
  date_to: '',
}

export function MovementsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const urlJobId = searchParams.get('job') || ''

  const [activeTab, setActiveTab] = useState('movements')
  const [filters, setFilters] = useState(INITIAL_FILTERS)
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [pageLimit, setPageLimit] = useState(DEFAULT_PAGE_LIMIT)
  const [offset, setOffset] = useState(0)
  const [toastMsg, setToastMsg] = useState('')
  const [backfillError, setBackfillError] = useState(null)
  const [backfillCooldownSeconds, setBackfillCooldownSeconds] = useState(0)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(filters.search.trim())
    }, 150)
    return () => window.clearTimeout(timer)
  }, [filters.search])

  useEffect(() => {
    if (backfillCooldownSeconds <= 0) return undefined
    const timer = window.setInterval(() => {
      setBackfillCooldownSeconds((prev) => (prev > 1 ? prev - 1 : 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [backfillCooldownSeconds])

  const { data: banksData } = useBanks()
  const { data: mappingsData } = useMappings()
  const { data: jobsData } = useActiveSyncJobs()
  const startJobMutation = useStartSyncJob()

  const mappings = useMemo(() => mappingsData?.mappings || [], [mappingsData])
  const banks = banksData?.banks || []
  const hasMappings = mappings.length > 0
  const hasActiveJob = (jobsData?.items || []).some(
    (j) => j.status === 'QUEUED' || j.status === 'RUNNING',
  )

  // Reenganchar un job activo si el usuario entra a /movements mientras corre un lote
  useEffect(() => {
    if (urlJobId || !jobsData?.items?.length) return
    const active = jobsData.items.find(
      (j) => j.status === 'QUEUED' || j.status === 'RUNNING',
    )
    if (active) {
      setSearchParams({ job: active.job_id }, { replace: true })
    }
  }, [urlJobId, jobsData, setSearchParams])

  const targetMapping = useMemo(() => {
    if (!mappings.length) return null
    if (filters.label_id) {
      return mappings.find((m) => m.label_id === filters.label_id) || mappings[0]
    }
    return mappings.find((m) => !m.checkpoint?.backfill_completed) || mappings[0]
  }, [mappings, filters.label_id])

  const handleNewTransactions = useCallback((res) => {
    setToastMsg(`Se incorporaron ${res.new_transactions} movimientos nuevos.`)
  }, [])

  // Actualizacion automatica silenciosa y suave en segundo plano (sin botones ni saltos de UI)
  useCheckNew({
    enabled: activeTab === 'movements',
    hasMappings,
    hasActiveJob,
    labelId: filters.label_id || null,
    onNewTransactions: handleNewTransactions,
  })

  const handleStartBackfillBatch = async () => {
    const labelId = targetMapping?.label_id
    const bankCode = targetMapping?.bank_code
    const labelName = targetMapping?.label_name

    if (!labelId || !bankCode) return
    setBackfillError(null)

    try {
      const created = await startJobMutation.mutateAsync({
        label_id: labelId,
        label_name: labelName || undefined,
        bank_code: bankCode,
        mode: 'backfill',
        max_batches: 1,
        allow_bank_reassignment: false,
      })
      setSearchParams({ job: created.job_id }, { replace: true })
    } catch (err) {
      if (err?.code === 'JOB_ALREADY_RUNNING') {
        try {
          const listRes = await fetchSyncJobs({ limit: 15, offset: 0 })
          const existing = (listRes?.items || []).find(
            (j) =>
              j.label_id === labelId &&
              (j.status === 'QUEUED' || j.status === 'RUNNING'),
          )
          if (existing) {
            setSearchParams({ job: existing.job_id }, { replace: true })
            setToastMsg('Se reengancho el procesamiento activo de esta etiqueta.')
            return
          }
        } catch {
          // Mostrar mensaje estandar si falla el reenganche auxiliar
        }
      }
      if (err?.code === 'GMAIL_RATE_LIMITED' || err?.code === 'GMAIL_UNAVAILABLE') {
        setBackfillCooldownSeconds(err.retryAfter || 30)
      }
      setBackfillError(err?.message || 'No se pudo iniciar el procesamiento de 50 mensajes.')
    }
  }

  const queryFilters = {
    limit: pageLimit,
    offset,
    bank_code: filters.bank_code || undefined,
    label_id: filters.label_id || undefined,
    transaction_type: filters.transaction_type || undefined,
    account_relationship: filters.account_relationship || undefined,
    date_from: filters.date_from || undefined,
    date_to: filters.date_to || undefined,
    search: debouncedSearch || undefined,
  }

  const {
    data: txData,
    isLoading: txLoading,
    error: txError,
    refetch: refetchTx,
  } = useTransactions(queryFilters, activeTab === 'movements')

  const { data: summaryData, isLoading: summaryLoading } = useFinancialSummary({
    bank_code: filters.bank_code || undefined,
    label_id: filters.label_id || undefined,
  })

  const handleFilterChange = (field, value) => {
    setFilters((prev) => ({ ...prev, [field]: value }))
    setOffset(0)
    if (field === 'search' && value === '') {
      setDebouncedSearch('')
    }
  }

  const handleResetFilters = () => {
    setFilters(INITIAL_FILTERS)
    setDebouncedSearch('')
    setOffset(0)
  }

  const handleLimitChange = (nextLimit) => {
    setPageLimit(nextLimit)
    setOffset(0)
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Movimientos bancarios"
        subtitle="Consulta tus transacciones procesadas, filtra por banco o fecha y solicita bloques adicionales de Gmail."
      />

      {toastMsg ? (
        <Toast message={toastMsg} tone="success" onDismiss={() => setToastMsg('')} />
      ) : null}

      <LiveSyncBar
        hasActiveJob={hasActiveJob}
        targetMapping={targetMapping}
        onLoadOlderBatch={handleStartBackfillBatch}
        isStartingBackfill={startJobMutation.isPending}
        backfillError={backfillError}
        backfillCooldownSeconds={backfillCooldownSeconds}
        activeJobId={urlJobId}
        onDismissJob={() => {
          const next = new URLSearchParams(searchParams)
          next.delete('job')
          setSearchParams(next, { replace: true })
        }}
      />

      <SummaryStrip summary={summaryData} isLoading={summaryLoading} />

      <div
        role="tablist"
        aria-label="Vistas de movimientos"
        className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border)] pb-2"
      >
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'movements'}
          onClick={() => setActiveTab('movements')}
          className={`inline-flex items-center gap-2 rounded-[var(--radius-md)] px-3.5 py-2 text-sm font-medium transition-colors ${
            activeTab === 'movements'
              ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent)]'
              : 'text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)] hover:text-[var(--color-text)]'
          }`}
        >
          <ArrowLeftRight size={15} aria-hidden="true" />
          Movimientos validos
          {summaryData ? (
            <span className="rounded-full bg-[var(--color-surface)] px-2 py-0.5 text-xs tabular-nums">
              {summaryData.total_transactions}
            </span>
          ) : null}
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'skipped'}
          onClick={() => setActiveTab('skipped')}
          className={`inline-flex items-center gap-2 rounded-[var(--radius-md)] px-3.5 py-2 text-sm font-medium transition-colors ${
            activeTab === 'skipped'
              ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent)]'
              : 'text-[var(--color-text-muted)] hover:bg-[var(--color-surface-muted)] hover:text-[var(--color-text)]'
          }`}
        >
          <MailX size={15} aria-hidden="true" />
          Correos omitidos / no transaccionales
        </button>
      </div>

      {activeTab === 'movements' ? (
        <div className="space-y-4">
          <MovementFilters
            filters={filters}
            banks={banks}
            mappings={mappings}
            onChangeFilter={handleFilterChange}
            onResetFilters={handleResetFilters}
          />

          <MovementsTable
            data={txData}
            isLoading={txLoading}
            error={txError}
            onRetry={() => refetchTx()}
            limit={pageLimit}
            offset={offset}
            onPageChange={setOffset}
            onLimitChange={handleLimitChange}
          />
        </div>
      ) : (
        <SkippedEmailsPanel labelId={filters.label_id} />
      )}
    </div>
  )
}
